"""Independent discrete-rod sensitivity study for a clamped cable and tapered boot under gravity."""

from functools import lru_cache
from itertools import combinations
import json

import mujoco
import numpy as np
from scipy.optimize import minimize, root
from scipy.linalg import qr
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

from harness_sleeve import ORIGINAL, installed_sleeve
from motor_harness import (
    BASE,
    DEST,
    KG_M,
    RADII,
    STARTS,
    Layout,
    carrier_frames,
    catenary,
    fixture_model,
    geom_gap,
    guided_drop,
    json_at,
    points,
)


def constraint_null_space(matrix):
    """Tangent directions that preserve all linearized length and endpoint constraints."""
    basis, triangular, _ = qr(matrix.T, mode="full", pivoting=True)
    diagonal = np.abs(np.diag(triangular))
    threshold = np.finfo(float).eps * max(matrix.shape) * diagonal.max()
    rank = np.count_nonzero(diagonal > threshold)
    free = basis[:, rank:]
    if np.linalg.norm(matrix @ free, ord=np.inf) > 1e-10 * max(
        1.0, np.linalg.norm(matrix, ord=np.inf)
    ):
        raise ValueError("unresolved cable constraint basis")
    return free


@lru_cache(maxsize=64)
def rod_jacobian_indices(m):
    # Each tangent component couples to its neighbor, its length multiplier
    # and one component of the common endpoint force. Only their values change.
    xyz = np.arange(3 * m)
    length = 3 * m + xyz // 3
    endpoint = 4 * m + xyz % 3
    rows = np.concatenate((xyz, xyz[:-3], xyz[3:], xyz, length, xyz, endpoint))
    cols = np.concatenate((xyz, xyz[3:], xyz[:-3], length, xyz, endpoint, xyz))
    order = np.lexsort((rows, cols))
    pointers = np.r_[0, np.cumsum(np.bincount(cols, minlength=4 * m + 3))]
    return order, rows[order].astype(np.int32), pointers.astype(np.int32)


def rod_jacobian(stiffness, v):
    m = len(stiffness)
    order, indices, pointers = rod_jacobian_indices(m)
    neighbor = np.repeat(stiffness.diagonal(1), 3)
    unit = v[: 3 * m]
    values = np.concatenate(
        (
            np.repeat(stiffness.diagonal() + v[3 * m : 4 * m], 3),
            neighbor,
            neighbor,
            unit,
            unit,
            -np.ones(6 * m),
        )
    )
    return csc_matrix((values[order], indices, pointers), shape=(4 * m + 3, 4 * m + 3))


def cartesian_equilibrium(seed, ds, ei, gravity, displacement):
    """Solve constrained rod equilibrium directly in Cartesian unit tangents."""
    m = len(seed) - 1
    bends = ei / ds
    diagonal = bends.copy()
    diagonal[:-1] += bends[1:]
    stiffness = np.diag(diagonal) - np.diag(bends[1:], 1) - np.diag(bends[1:], -1)
    scale = max(1.0, np.median(bends))
    stiffness /= scale
    applied = np.zeros((m, 3))
    applied[:, 2] = gravity[1:] / scale
    applied[0] -= bends[0] / scale * seed[0]
    target = displacement / ds - seed[0]
    blocks = np.arange(m)[:, None] * 3 + np.arange(3)
    offsets = np.arange(m) + 3 * m

    def residual(v):
        t = v[: 3 * m].reshape(m, 3)
        return np.r_[
            (stiffness @ t + applied + v[3 * m : 4 * m, None] * t - v[-3:]).ravel(),
            0.5 * (np.sum(t * t, axis=1) - 1),
            target - t.sum(axis=0),
        ]

    def jac(v):
        t = v[: 3 * m].reshape(m, 3)
        mat = np.zeros((4 * m + 3, 4 * m + 3))
        mat[: 3 * m, : 3 * m] = np.kron(
            stiffness + np.diag(v[3 * m : 4 * m]), np.eye(3)
        )
        mat[blocks, offsets[:, None]] = mat[offsets[:, None], blocks] = t
        mat[: 3 * m, -3:] = -np.tile(np.eye(3), (m, 1))
        mat[-3:, : 3 * m] = mat[: 3 * m, -3:].T
        return mat

    tangents = seed[1:]
    grad = stiffness @ tangents + applied
    projectors = np.eye(3) - tangents[:, :, None] * tangents[:, None, :]
    force = np.linalg.lstsq(
        projectors.sum(axis=0), np.einsum("ijk,ik->j", projectors, grad), rcond=None
    )[0]
    multipliers = np.einsum("ij,ij->i", tangents, force - grad)
    guess = np.r_[tangents.ravel(), multipliers, force]
    # Each bend couples only adjacent segments. Newton steps on the sparse
    # saddle matrix avoid a dense QR factorization on long moving spans.
    v = guess
    for _ in range(10):
        error = residual(v)
        if np.linalg.norm(error, ord=np.inf) < 1e-12:
            break
        system = rod_jacobian(stiffness, v)
        step = spsolve(system, error)
        if not np.all(np.isfinite(step)):
            break
        trial = v - step
        if np.linalg.norm(residual(trial)) >= np.linalg.norm(error):
            break
        v = trial
    if np.linalg.norm(residual(v), ord=np.inf) > 1e-10:
        v = root(residual, guess, jac=jac, options={"xtol": 1e-10}).x
    err = residual(v)
    if (
        not np.all(np.isfinite(v))
        or max(abs(err[: 3 * m])) * scale > 1e-5
        or max(abs(err[3 * m : 4 * m])) > 1e-11
        or np.linalg.norm(err[-3:]) * ds > 1e-6
    ):
        return None
    K = jac(v)
    free = constraint_null_space(K[3 * m :, : 3 * m])
    eigen = np.linalg.eigvalsh(free.T @ K[: 3 * m, : 3 * m] @ free)[0] * scale
    if eigen <= 0:
        return None
    return (
        np.vstack([seed[0], v[: 3 * m].reshape(m, 3)]),
        v[-3:] * scale / ds,
        max(abs(err[: 3 * m])) * scale,
        eigen,
    )


def minimum_equilibrium(seed, ds, ei, gravity, displacement):
    n = len(seed)
    length = ds * n
    axis = seed[0]
    fixed = np.eye(3)[np.abs(seed).argmin(axis=1)]
    e1 = np.cross(seed, fixed)
    e1 /= np.linalg.norm(e1, axis=1)[:, None]
    e2 = np.cross(seed, e1)

    def tangents(x):
        xy = x.reshape(n - 1, 2)
        raw = seed[1:] + xy[:, :1] * e1[1:] + xy[:, 1:] * e2[1:]
        norm = np.linalg.norm(raw, axis=1)[:, None]
        t = raw / norm
        jac = np.stack(
            [(e - np.sum(e * t, axis=1)[:, None] * t) / norm for e in (e1[1:], e2[1:])],
            axis=-1,
        )
        return np.vstack([axis, t]), jac

    def energy(x):
        t, j = tangents(x)
        changes = np.diff(t, axis=0)
        moments = (ei / ds)[:, None] * changes
        value = float(np.sum(moments * changes) / 2 + gravity @ t[:, 2])
        grad = np.zeros_like(t)
        grad[:, 2] = gravity
        grad[:-1] -= moments
        grad[1:] += moments
        return value, np.einsum("ij,ijk->ik", grad[1:], j).ravel()

    def closure(x):
        return ds * tangents(x)[0].sum(axis=0) - displacement

    def closure_jac(x):
        return ds * tangents(x)[1].transpose(1, 0, 2).reshape(3, -1)

    initial = np.zeros(2 * (n - 1))

    def scaled(x):
        v, g = energy(x)
        return v / 100, g / 100

    sol = minimize(
        scaled,
        initial,
        jac=True,
        method="SLSQP",
        constraints=[
            dict(
                type="eq",
                fun=lambda x: closure(x) / length,
                jac=lambda x: closure_jac(x) / length,
            )
        ],
        options={"ftol": 1e-10, "maxiter": 100},
    )

    # Refine both force stationarity and geometric closure. Classify iteration exits
    # by physical residuals and positive constrained stiffness at the returned shape.
    def lagrange(x, force):
        return energy(x)[1] - closure_jac(x).T @ force

    def stationary(v):
        return np.r_[lagrange(v[:-3], v[-3:]) / 100, closure(v[:-3]) / length]

    m0 = np.linalg.lstsq(closure_jac(sol.x).T, energy(sol.x)[1], rcond=None)[0]
    equilibrium = root(stationary, np.r_[sol.x, m0], options={"xtol": 1e-9})
    x, multiplier = equilibrium.x[:-3], equilibrium.x[-3:]
    if np.linalg.norm(closure(x)) > 1e-5 or np.max(abs(lagrange(x, multiplier))) > 1e-4:
        raise ValueError("cable equilibrium failed its force or endpoint residual")
    hessian = np.column_stack(
        [
            (lagrange(x + dx, multiplier) - lagrange(x - dx, multiplier)) / 2e-5
            for dx in 1e-5 * np.eye(len(x))
        ]
    )
    null = constraint_null_space(closure_jac(x))
    eig = np.linalg.eigvalsh(null.T @ ((hessian + hessian.T) / 2) @ null)[0]
    if eig <= 0:
        raise ValueError("cable equilibrium lacks positive constrained stiffness")
    t, _ = tangents(x)
    grad = energy(x)[1]
    J = closure_jac(x)
    # dE / d(end-start) = constraint multiplier. End support force on the cable.
    multiplier = np.linalg.lstsq(J.T, grad, rcond=None)[0]
    imbalance = max(abs(grad - J.T @ multiplier))
    if not np.isfinite(imbalance) or imbalance >= 0.015:
        raise ValueError("cable equilibrium failed its support-force check")
    return t, multiplier, imbalance, eig


def seed_from_span(curve, segments):
    distance = np.r_[0, np.linalg.norm(np.diff(curve, axis=0), axis=1).cumsum()]
    stations = np.linspace(0, distance[-1], segments + 1)
    knots = np.column_stack([np.interp(stations, distance, col) for col in curve.T])
    seed = np.diff(knots, axis=0)
    return seed / np.linalg.norm(seed, axis=1)[:, None]


def cold_clamp_continuation(start, axis, end, length, wire, n, ds, ei, gravity):
    """Initialize a cold span by gradually rotating its natural gravity tangent to the clamp."""
    curve = catenary(start, end, length, KG_M[wire])
    seed = seed_from_span(curve.points, n)
    natural = seed[0].copy()
    # Rotate by equal angles in the natural/clamp plane, including reversed tangents.
    angle = np.arccos(np.clip(natural @ axis, -1, 1))
    normal = axis - natural * (natural @ axis)
    if np.linalg.norm(normal) < 1e-10:
        normal = np.cross(natural, np.eye(3)[np.argmin(abs(natural))])
    normal /= np.linalg.norm(normal)
    for theta in np.linspace(0, angle, max(2, int(np.ceil(angle / 0.15)) + 1)):
        seed[0] = natural * np.cos(theta) + normal * np.sin(theta)
        if theta == angle:
            seed[0] = axis
        result = cartesian_equilibrium(seed, ds, ei, gravity, end - start)
        if result is None:
            result = minimum_equilibrium(seed, ds, ei, gravity, end - start)
        seed = result[0].copy()
    return result


def elastic_span(
    start,
    axis,
    end,
    length,
    wire,
    mesh_mm,
    cable_ei,
    boot_modulus,
    sleeve=ORIGINAL,
    *,
    fast=False,
    previous_tangents=None,
):
    """Minimize gravitational and bending energy with fixed link lengths and endpoint position."""
    n = round(length / mesh_mm)
    ds = length / n
    if previous_tangents is None or not fast:
        try:
            guide, _, _ = guided_drop(start, axis, end, length, KG_M[wire])
            guided_seed = True
        except ValueError:
            # The boot-tangent approximation can fail near taut cuts. The gravity-only
            # span still seeds the rod solve, whose first segment is clamped below.
            guide = catenary(start, end, length, KG_M[wire])
            guided_seed = False
        seed = seed_from_span(guide.points, n)
    else:
        guided_seed = False
    if previous_tangents is not None:
        seed = np.array(previous_tangents, copy=True)
    seed[0] = axis
    # Uniform effective cable EI, plus the tapered annular boot EI at the segment interfaces.
    stations = ds * np.arange(1, n)
    r = RADII[wire]
    wall = sleeve.wall(stations)
    ei = cable_ei + boot_modulus * np.pi / 4 * ((r + wall) ** 4 - r**4)
    # Segment weights. The 1150 kg/m3 sleeve has the neutral CAD cross-section.
    mid = ds * (np.arange(n) + 0.5)
    h = sleeve.wall(mid)
    w = ds * 9.81 * (KG_M[wire] / 1000 + 1150e-9 * np.pi * ((r + h) ** 2 - r**2))
    gravity = ds * (np.cumsum(w[::-1])[::-1] - 0.5 * w)
    displacement = end - start

    solution = (
        cartesian_equilibrium(seed, ds, ei, gravity, displacement) if fast else None
    )
    method = "cartesian" if solution is not None else "minimum-energy"
    if solution is None:
        try:
            solution = minimum_equilibrium(seed, ds, ei, gravity, displacement)
        except ValueError:
            if not fast or previous_tangents is not None:
                raise
            solution = cold_clamp_continuation(
                start, axis, end, length, wire, n, ds, ei, gravity
            )
            method = "cold-clamp-continuation"
    t, multiplier, imbalance, eig = solution
    path = np.vstack([start, start + ds * np.cumsum(t, axis=0)])
    np.testing.assert_allclose(
        np.linalg.norm(np.diff(path, axis=0), axis=1), ds, rtol=1e-10
    )
    delta = np.linalg.norm(np.diff(t, axis=0), axis=1)
    weights = np.zeros((n, 3))
    weights[:, 2] = -w
    relative_midpoints = (path[:-1] + path[1:]) * 0.5 - start
    clamp_force = multiplier + weights.sum(axis=0)
    clamp_moment = np.cross(end - start, multiplier) + np.cross(
        relative_midpoints, weights
    ).sum(axis=0)
    return path, dict(
        solver=method,
        potential_nmm=float(0.5 * np.sum((ei / ds) * delta**2) + gravity @ t[:, 2]),
        weight_n=float(w.sum()),
        force_on_clamp_n=clamp_force.tolist(),
        moment_on_clamp_nmm=clamp_moment.tolist(),
        segments=n,
        segment_length_mm=ds,
        min_radius_mm=float(ds / delta.max()),
        max_support_n=float(
            max(
                np.linalg.norm(multiplier), np.linalg.norm([0, 0, w.sum()] - multiplier)
            )
        ),
        end_support_on_cable_n=multiplier.tolist(),
        stationarity_residual_nmm=float(imbalance),
        min_reduced_stiffness_nmm=float(eig),
        shape_distance_to_prescribed_mm=float(max(cKDTree(guide.points).query(path)[0]))
        if guided_seed
        else None,
        endpoint_residual_mm=float(np.linalg.norm(path[-1] - end)),
    )


def inspect(
    layout, q, mesh_mm, ei, modulus, lengths_mm=None, sleeve=None, include_paths=False
):
    c = layout.harness
    lengths = c["lengths_mm"] if lengths_mm is None else lengths_mm
    model, _ = fixture_model(layout, c["clocks"])
    d = mujoco.MjData(model)
    d.qpos[:] = np.radians(q)
    mujoco.mj_forward(model, d)
    lines = []
    records = []
    protrusion = min_gap = pair_gap = np.inf
    for i, f in enumerate(carrier_frames(layout, q, c["clocks"])):
        for k, p in enumerate(points(f, STARTS)):
            label = f"J{i + 1}-{('motor', 'feedback')[k]}"
            line, row = elastic_span(
                p,
                f[:3, 1],
                np.array(c["anchors_mm"][i][k]),
                lengths[i][k],
                k,
                mesh_mm,
                ei[label] if isinstance(ei, dict) else ei,
                modulus[label] if isinstance(modulus, dict) else modulus,
                sleeve or installed_sleeve(c, label),
            )
            row["lead"] = label
            radius = (
                RADII[k] + 3
            )  # maximum boot OD conservatively used on entire extension
            # Sample each straight rod segment at <=2 mm for independent surface clearance.
            factor = int(np.ceil(row["segment_length_mm"] / 2))
            u = np.arange(factor) / factor
            dense = np.vstack(
                [
                    (
                        line[:-1, None]
                        + u[None, :, None] * np.diff(line, axis=0)[:, None]
                    ).reshape(-1, 3),
                    line[-1],
                ]
            )
            for g in range(model.ngeom):
                if model.geom(g).name.startswith(f"H{i}-"):
                    continue
                min_gap = min(
                    min_gap, float(geom_gap(model, d, g, dense).min() - radius - 1)
                )
            protrusion = min(protrusion, float(((line - line[0]) @ f[:3, 1]).min()))
            lines.append((dense, radius))
            records.append(row)
    for (p, a), (v, b) in combinations(lines, 2):
        pair_gap = min(pair_gap, float(cKDTree(p).query(v)[0].min() - a - b - 2))
    return dict(
        mesh_mm=mesh_mm,
        cable_ei_nmm2=ei,
        boot_modulus_mpa=modulus,
        min_bend_mm=min(r["min_radius_mm"] for r in records),
        max_support_n=max(r["max_support_n"] for r in records),
        min_drop_to_solid_mm=min_gap,
        min_drop_to_drop_mm=pair_gap,
        min_exit_forward_mm=protrusion,
        max_shape_distance_mm=max(
            (
                r["shape_distance_to_prescribed_mm"]
                for r in records
                if r["shape_distance_to_prescribed_mm"] is not None
            ),
            default=None,
        ),
        leads=records,
        **({"paths": lines} if include_paths else {}),
    )


if __name__ == "__main__":
    layout = Layout.read(BASE / "six-axis-360-ace-rack.json")
    pose = json_at(DEST / "installed-pose.json")["joints_deg"]
    report = {}
    for name, q in (("home", [0] * 6), ("centered", pose)):
        rows = []
        # Values are sensitivity inputs; the ordered cable and molding need measured EI.
        for h, ei, E in (
            (20, 5000, 8),
            (12, 5000, 8),
            (8, 5000, 8),
            (12, 1000, 2),
            (12, 20000, 20),
        ):
            row = inspect(layout, q, h, ei, E)
            rows.append(row)
            print(
                name,
                h,
                ei,
                round(row["min_bend_mm"], 2),
                round(row["min_drop_to_drop_mm"], 2),
                flush=True,
            )
        report[name] = rows
    (DEST / "elastic-spans.json").write_text(json.dumps(report, indent=2) + "\n")
