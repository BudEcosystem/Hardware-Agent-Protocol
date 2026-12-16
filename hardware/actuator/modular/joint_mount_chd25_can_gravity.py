"""Static sensitivity of the longest CAN span in the six-axis park pose."""

import csv
import json
from pathlib import Path
from shutil import copyfile

import numpy as np
from scipy.optimize import minimize

from joint_mount_chd25_can_spans import WORK, ZERO, path

MASS_KG_PER_M = 0.103
GRAVITY = 9.80665
OUT = WORK / "park-cable-bench"


def centerline(links):
    mounts = json.loads((WORK / "grip-replay.json").read_text())
    design = json.loads((WORK / "full-span-design.json").read_text())["rows"][0]
    points = path(0, mounts, np.array([0.0]), design, n=512)[0][0]
    points = (points @ ZERO[0, :3, :3].T + ZERO[0, :3, 3]) / 1000
    distance = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    grid = np.linspace(0, distance[-1], links + 1)
    nominal = np.stack([np.interp(grid, distance, col) for col in points.T], axis=1)
    return nominal, design[0] / 1000 / links


def solve(nominal, ds, rigidity, guided, seed=0):
    # Nondimensional positions use one link as the length unit. Endpoint
    # directions come from the straight portions at the two installed grips.
    n = len(nominal) - 1
    r = (nominal - nominal[0]) / ds
    for outer, inner in ((0, 1), (n, n - 1)):
        delta = r[inner] - r[outer]
        r[inner] = r[outer] + delta / np.linalg.norm(delta)
    fixed = [0, 1, n - 1, n]
    if guided:
        fixed.extend([n // 4, n // 2, 3 * n // 4])
    free = np.setdiff1d(np.arange(n + 1), fixed)
    active = np.flatnonzero(
        np.isin(np.arange(n), free) | np.isin(np.arange(1, n + 1), free)
    )
    edges = np.diff(np.eye(n + 1), axis=0)
    bend = np.diff(edges, axis=0)
    curvature = bend.T @ bend
    gravity = MASS_KG_PER_M * GRAVITY * ds**3 / rigidity

    def unpack(x):
        p = r.copy()
        p[free] = x.reshape(-1, 3)
        return p

    def objective(x):
        p = unpack(x)
        grad = curvature @ p
        grad[:, 2] += gravity
        return 0.5 * np.sum((bend @ p) ** 2) + gravity * p[:, 2].sum(), grad[
            free
        ].ravel()

    def residual(x):
        d = np.diff(unpack(x), axis=0)[active]
        return 0.5 * (np.sum(d * d, axis=1) - 1)

    def jac(x):
        d = np.diff(unpack(x), axis=0)[active]
        return (edges[np.ix_(active, free)][:, :, None] * d[:, None, :]).reshape(
            len(active), -1
        )

    x0 = r[free].copy()
    x0[:, 2] -= seed * np.sin(np.pi * free / n)
    result = minimize(
        objective,
        x0.ravel(),
        jac=True,
        method="SLSQP",
        constraints=[dict(type="eq", fun=residual, jac=jac)],
        options=dict(ftol=1e-12, maxiter=1500),
    )
    if not result.success:
        raise RuntimeError(result.message)
    p = unpack(result.x) * ds + nominal[0]
    d = np.diff(p, axis=0)
    length_error = np.max(abs(np.linalg.norm(d, axis=1) - ds))
    A = jac(result.x).T
    gradient = result.jac
    kkt = np.max(abs(gradient - A @ np.linalg.lstsq(A, gradient, rcond=None)[0]))
    if length_error > 1e-8 or kkt > 2e-5:
        raise RuntimeError(f"Rod equilibrium residuals {length_error}, {kkt}")
    return p, dict(
        max_departure_mm=float(np.linalg.norm(p - nominal, axis=1).max() * 1000),
        greatest_downward_departure_mm=float((nominal[:, 2] - p[:, 2]).max() * 1000),
        max_link_error_mm=float(length_error * 1000),
        stationarity_inf_dimensionless=float(kkt),
        objective=float(result.fun),
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with (OUT / "park-centerlines.csv").open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "links",
                "assumed EI (Nm^2)",
                "interior point guides",
                "distance from J1 (mm)",
                "nominal X (mm)",
                "nominal Y (mm)",
                "nominal Z (mm)",
                "solved X (mm)",
                "solved Y (mm)",
                "solved Z (mm)",
            ]
        )
        for n in (32, 64, 96):
            nominal, ds = centerline(n)
            for rigidity in (0.01, 0.05, 0.25):
                for guided in (False, True):
                    trials = [
                        solve(nominal, ds, rigidity, guided, seed) for seed in (0, 2)
                    ]
                    p, stats = min(trials, key=lambda pair: pair[1]["objective"])
                    rows.append(
                        dict(
                            links=n,
                            assumed_EI_Nm2=rigidity,
                            guides=3 if guided else 0,
                            seed_solution_difference_mm=float(
                                np.linalg.norm(
                                    trials[0][0] - trials[1][0], axis=1
                                ).max()
                                * 1000
                            ),
                            **stats,
                        )
                    )
                    for i, (a, b) in enumerate(zip(nominal, p)):
                        writer.writerow(
                            [
                                n,
                                rigidity,
                                3 if guided else 0,
                                round(i * ds * 1000, 3),
                                *np.round(np.r_[a, b] * 1000, 4),
                            ]
                        )
    (OUT / "park-equilibria.json").write_text(json.dumps(rows, indent=2) + "\n")


def first_article_sheet():
    with (OUT / "bench-measurements.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "test",
                "cable lot",
                "temperature C",
                "clock about cable (deg)",
                "free length mm",
                "test mass plus hanger g",
                "repeat",
                "tare tip height mm",
                "loaded tip height mm",
                "unloaded tip height mm",
                "grip slip mm",
                "instrument ID and resolution",
                "remarks",
            ]
        )
        for clock in (0, 90):
            for overhang in (100, 150):
                for mass in (10, 20):
                    for repeat in range(1, 4):
                        writer.writerow(
                            ["cantilever", "", "", clock, overhang, mass, repeat]
                            + [""] * 6
                        )
    nominal, ds = centerline(96)
    with (OUT / "park-fixture-points.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "feature",
                "material distance from J1 mm",
                "park X mm",
                "park Y mm",
                "park Z mm",
                "measured X mm",
                "measured Y mm",
                "measured Z mm",
            ]
        )
        for i in range(0, 97, 6):
            role = (
                "grip face"
                if i in (0, 96)
                else "guide trial"
                if i % 24 == 0
                else "survey mark"
            )
            writer.writerow(
                [
                    role,
                    round(i * ds * 1000, 3),
                    *np.round(nominal[i] * 1000, 3),
                    "",
                    "",
                    "",
                ]
            )


if __name__ == "__main__":
    main()
    first_article_sheet()
    copyfile(Path(__file__).with_name("chd25-can-park-bench.md"), OUT / "README.md")
