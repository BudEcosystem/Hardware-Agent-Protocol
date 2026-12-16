"""Planar inextensible cable sensitivity under gravity between the two fixed grips."""

import json
import numpy as np
from scipy.optimize import minimize
from scipy.linalg import null_space
from joint_mount_chd_cabinet import DEST, JACKET_MM, route

# Assumed sensitivity values for an unmeasured composite cable, N m².
STIFFNESS = (0.001, 0.005, 0.020, 0.100)
MASS_PER_M = 0.060


def mesh(n, path=route):
    edges = path(0)[:-1]
    ds = []
    angles = []
    points = [edges[0].start[[0, 2]] * [-0.001, 0.001]]
    for edge in edges:
        count = max(2, round(n * edge.length / sum(e.length for e in edges)))
        start = np.arctan2(edge.tangent[2], -edge.tangent[0])
        end = np.arctan2(edge.end_tangent()[2], -edge.end_tangent()[0])
        angles.extend(np.linspace(start, end, count + 1)[:-1])
        ds.extend([edge.length * 0.001 / count] * count)
        points.extend(
            edge.at(np.linspace(0, 1, count + 1)[1:])[:, [0, 2]] * [-0.001, 0.001]
        )
    return np.array(ds), np.array([*angles, end]), np.array(points)


def integral(ds, theta):
    # Exact position increments for each constant-curvature element.
    h = np.diff(theta) / 2
    mid = (theta[:-1] + theta[1:]) / 2
    d = np.c_[np.cos(mid), np.sin(mid)]
    normal = np.c_[-d[:, 1], d[:, 0]]
    sinc = np.sinc(h / np.pi)
    derivative = np.zeros_like(h)
    good = abs(h) > 1e-4
    derivative[good] = (h[good] * np.cos(h[good]) - np.sin(h[good])) / h[good] ** 2
    derivative[~good] = -h[~good] / 3 + h[~good] ** 3 / 30
    delta = ds[:, None] * sinc[:, None] * d
    left = ds[:, None] / 2 * (sinc[:, None] * normal - derivative[:, None] * d)
    right = ds[:, None] / 2 * (sinc[:, None] * normal + derivative[:, None] * d)
    return delta, left, right


def solve(
    n,
    stiffness,
    formed,
    support=False,
    gravity=9.81,
    path=route,
    free_delta_mm=0.0,
    *,
    mass_per_m=MASS_PER_M,
    jacket_mm=JACKET_MM,
):
    ds, design, nominal = mesh(n, path)
    # A guided bend follows the nominal R50.4 surface up to the end of its first arc.
    end_arc = int(np.argmin(abs(np.cumsum(ds) - path(0)[0].length / 1000))) + 1
    pinned = np.zeros(len(design), bool)
    pinned[[0, -1]] = True
    if support:
        pinned[: end_arc + 1] = True
    remaining = slice(end_arc if support else 0, None)
    ds[remaining] *= 1 + free_delta_mm / (ds[remaining].sum() * 1000)
    if ds[remaining].sum() + 1e-12 < np.linalg.norm(
        nominal[-1] - nominal[end_arc if support else 0]
    ):
        raise ValueError("remaining cable is shorter than the grip-to-guide chord")
    free = ~pinned
    natural = np.diff(design) if formed else np.zeros_like(ds)
    w = mass_per_m * gravity * ds
    # Trapezoidal gravitational potential on each exact element.
    force = np.cumsum(w[::-1])[::-1] - w / 2

    def unpack(x):
        t = design.copy()
        t[free] = x
        return t

    def objectives(x):
        t = unpack(x)
        e = np.diff(t) - natural
        delta, left, right = integral(ds, t)
        bending = stiffness * e / ds
        grad = np.zeros_like(t)
        grad[:-1] += force * left[:, 1] - bending
        grad[1:] += force * right[:, 1] + bending
        value = stiffness / 2 * np.sum(e * e / ds) + force @ delta[:, 1]
        return value, grad[free]

    def closure(x):
        delta, left, right = integral(ds, unpack(x))
        jac = np.zeros((len(design), 2))
        jac[:-1] += left
        jac[1:] += right
        return delta.sum(0) - (nominal[-1] - nominal[0]), jac[free].T

    # Use the rod bending energy as the coordinate metric. Its stiffness grows
    # with mesh refinement if the nodal angle increments are optimized directly.
    difference = np.diff(np.eye(len(design)), axis=0)[:, free]
    hessian = stiffness * difference.T @ (difference / ds[:, None])
    basis = np.linalg.solve(np.linalg.cholesky(hessian).T, np.eye(free.sum()))

    def value(u):
        e, grad = objectives(design[free] + basis @ u)
        return e, grad @ basis

    def constraint(u):
        c, j = closure(design[free] + basis @ u)
        return c, j @ basis

    result = minimize(
        value,
        np.zeros(free.sum()),
        jac=True,
        method="SLSQP",
        constraints=[
            dict(
                type="eq",
                fun=lambda u: constraint(u)[0],
                jac=lambda u: constraint(u)[1],
            )
        ],
        options=dict(ftol=2e-12, maxiter=350),
    )
    x = design[free] + basis @ result.x
    err, jac = closure(x)
    g = objectives(x)[1]
    if not result.success or np.linalg.norm(err) > 2e-8:
        raise ValueError(f"{n=} {stiffness=} {formed=} {support=} {result.message}")
    theta = unpack(x)
    delta = integral(ds, theta)[0]
    pts = np.vstack([nominal[0], nominal[0] + np.cumsum(delta, axis=0)])
    # Include interior extrema where the tangent crosses zero on an element.
    zs = list(pts[:, 1])
    for i, (a, b) in enumerate(zip(theta[:-1], theta[1:])):
        if a * b < 0:
            zs.append(pts[i, 1] + ds[i] * (np.cos(a) - 1) / (b - a))
    return (
        dict(
            elements=len(ds),
            EI_Nm2=stiffness,
            natural_shape="formed" if formed else "straight",
            guided_root_bend=support,
            min_table_gap_mm=min(zs) * 1000 - jacket_mm / 2,
            min_bend_radius_mm=1000 / np.max(abs(np.diff(theta) / ds)),
            maximum_displacement_mm=1000 * np.linalg.norm(pts - nominal, axis=1).max(),
            end_error_mm=1000 * np.linalg.norm(err),
            projected_energy_gradient=float(
                np.linalg.norm(null_space(jac).T @ g, ord=np.inf)
            ),
        ),
        pts,
        nominal,
    )


def run():
    rows = []
    curves = {}
    for formed in (False, True):
        for supported in (False, True):
            for stiffness in STIFFNESS:
                for n in (40, 80):
                    row, pts, spec = solve(n, stiffness, formed, supported)
                    rows.append(row)
                    if n == 80:
                        curves[
                            f"{row['natural_shape']}-{int(supported)}-{stiffness}"
                        ] = pts
    curves["nominal"] = spec
    np.savez_compressed(DEST / "elastic-curves.npz", **curves)
    (DEST / "elastic-study.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    run()
