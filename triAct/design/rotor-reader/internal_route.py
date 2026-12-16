"""Fit the six individual internal leads against the actual cartridge and new cassette."""

from pathlib import Path
import json, sys
import numpy as np
from scipy.interpolate import BSpline
from scipy.optimize import minimize
from scipy.spatial import cKDTree, ConvexHull
import igl
from wires import E, D, PIN

P = Path(__file__).resolve().parent


def run(dd):
    q = np.load(dd / "core.npz")
    new = np.load(P / "cad/shapes.npz")
    lookup = json.loads((P / "cad/parts.json").read_text())
    data = [
        (str(n), q["v" + str(i)], q["f" + str(i)]) for i, n in enumerate(q["names"])
    ]
    data.extend(
        (rec["label"], new[k + "v"], new[k + "f"])
        for k, rec in lookup.items()
        if rec["group"] != "head"
    )
    V = []
    F = []
    ends = []
    labels = []
    ofs = 0
    nf = 0
    hulls = []
    for n, v, f in data:
        if n == "Captured sensor cord grommet" or n == "Sensor jacket inside cord grip":
            pass
        if n in (
            "Cartridge | Seat with four-way lead comb",
            "Stationary stay | two-hole jacket",
            "Selected winding / variable shaft",
        ):
            continue
        if (v.max(0) < [-23.0, 2.0, 16.0]).any() or (
            v.min(0) > [-5.0, 28.0, 32.0]
        ).any():
            continue
        if n.startswith(
            ("Motor mounting /", "Floor mounting /", "Spindle | Ground tower")
        ):
            hulls.append(np.unique(ConvexHull(v).equations.round(7), axis=0))
        V.append(v)
        F.append(f + ofs)
        ofs += len(v)
        nf += len(f)
        labels.append(n)
        ends.append(nf)
    v = np.vstack(V).astype(float)
    f = np.vstack(F).astype("int64")
    tree = igl.AABB()
    tree.init(v, f)
    curves = {}
    summary = {}
    allprev = []
    prior_results = (
        json.loads((P / "review/wire-shape.json").read_text())
        if "--last" in sys.argv
        else {}
    )
    old_curves = np.load(P / "cad/internal.npz") if prior_results else None
    for i, pin in enumerate(PIN):
        if prior_results and i < 5:
            curves[pin] = old_curves[pin]
            summary[pin] = prior_results[pin]
            allprev.append(curves[pin])
            continue
        off = (i - 2.5) * 1.10
        perp = np.array([D[1], -D[0], 0.0])
        ring = (0.38 * (i - 2.5)) * perp + (0.34 if i % 2 == 0 else -0.34) * np.array(
            [0.0, 0.0, 1.0]
        )
        p0 = np.array([-15.5 + off, 4.05, 19.45])
        end = E + D + ring
        C = np.array(
            [
                p0,
                p0 + [0, 0.45, 0],
                p0 + [0, 1.2, 0],
                [-15.5 + off, 8.6, 19.11],
                [-15.4 + off * 0.8, 10.30, 19.20],
                [-13.5 + off * 0.6, 12.7, 20.5],
                [-11.2 + off * 0.55, 14.3, 23.1],
                [-9.9 + off * 0.48, 16.1, 26.1],
                end - D * 7.0,
                end - D * 5.0,
                end - D * 3.0,
                end - D * 1.5,
                end,
            ]
        )
        K = len(C)
        kn = np.r_[np.zeros(3), np.linspace(0, 1, K - 2), np.ones(3)]
        sp = BSpline(kn, np.eye(K), 3)
        t = np.linspace(0, 1, 130)
        S = sp(t)
        R = sp(t, 1)
        Q = sp(t, 2)
        idx = np.arange(3, K - 5)
        ref = C.copy()
        other = cKDTree(np.concatenate(allprev)) if allprev else None

        def fun(flat):
            c = C.copy()
            c[idx] = flat.reshape(-1, 3)
            p = S @ c
            dv, ix, near = tree.squared_distance(v, f, p)
            d = np.sqrt(dv)
            e = np.minimum(d - 0.43, 0)
            cost = 240 * e @ e
            g = S.T @ ((480 * e / np.maximum(d, 1e-6))[:, None] * (p - near))
            rad = np.linalg.norm(p[:, :2], axis=1)
            short = np.minimum(rad - 12.35, 0)
            cost += 1700 * short @ short
            g[:, :2] += S.T @ ((3400 * short / rad)[:, None] * p[:, :2])
            zz = np.minimum(p[:, 2] - 19.10, 0)
            cost += 3500 * zz @ zz
            g[:, 2] += S.T @ (7000 * zz)
            for eq in hulls:
                dist0 = p @ eq[:, :3].T + eq[:, 3]
                idxside = dist0.argmax(1)
                de = dist0[np.arange(len(p)), idxside]
                shortage = np.minimum(de - 0.47, 0)
                cost += 1100 * shortage @ shortage
                g += S.T @ ((2200 * shortage)[:, None] * eq[idxside, :3])
            if other:
                d, j = other.query(p)
                e = np.minimum(d - 0.83, 0)
                cost += 750 * e @ e
                g += S.T @ (
                    (1500 * e / np.maximum(d, 1e-6))[:, None] * (p - other.data[j])
                )
            vel = R @ c
            acc = Q @ c
            speed = np.linalg.norm(vel, axis=1)
            normal = np.cross(vel, acc)
            length = np.linalg.norm(normal, axis=1)
            unit = normal / np.maximum(length[:, None], 1e-9)
            k = length / speed**3
            over = np.maximum(k - 1 / 3.40, 0)
            wb = 40000 if i == 5 else 8000
            cost += wb * over @ over
            g += R.T @ (
                (2 * wb * over)[:, None]
                * (
                    np.cross(acc, unit) / speed[:, None] ** 3
                    - 3 * k[:, None] * vel / speed[:, None] ** 2
                )
            )
            g += Q.T @ (
                (2 * wb * over)[:, None] * np.cross(unit, vel) / speed[:, None] ** 3
            )
            dev = c - ref
            cost += 0.20 * (dev * dev).sum()
            g += 0.40 * dev
            return cost, g[idx].ravel()

        seeds = [C[idx].copy()]
        if prior_results:
            seeds.insert(0, np.asarray(prior_results[pin]["spline_controls"])[idx])
        if i:
            prior = np.asarray(summary[PIN[i - 1]]["spline_controls"])
            startshift = C[0] - prior[0]
            endshift = C[-1] - prior[-1]
            shifts = np.linspace(startshift, endshift, K)
            seeds.append((prior + shifts)[idx])
        if i >= 2:
            for move in (
                [-2, 1, 1],
                [2, -0.5, 2],
                [3, -1, 1],
                [-3, 1, -0.2],
                [1.6, 0, 0.8],
                [0.5, -1.2, 0.6],
                [2.0, 0.5, 1.1],
                [0, 0.7, -1.6],
                [-1.2, 0.3, 1.4],
            ):
                adjust = np.sin(np.linspace(0, np.pi, K))[:, None] * np.asarray(move)
                seeds.append((prior + shifts + adjust)[idx])
        best = None
        for seed in seeds:
            test = minimize(
                fun,
                seed.ravel(),
                jac=True,
                method="L-BFGS-B",
                options={"maxiter": 360, "ftol": 1e-9},
            )
            if best is None or test.fun < best.fun:
                best = test
        C[idx] = best.x.reshape(-1, 3)
        if i == 5:
            # Last line is crowded between the original bridge and the head
            # carrier. Enforce simultaneous radial-bend / continuous spacing
            # constraints instead of selecting by a weighted score alone.
            tc = np.linspace(0, 1, 181)
            SS = sp(tc)
            RR = sp(tc, 1)
            QQ = sp(tc, 2)
            SSv = SS[:, idx]
            RRv = RR[:, idx]
            QQv = QQ[:, idx]

            def cj(x):
                c = C.copy()
                c[idx] = x.reshape(-1, 3)
                points = SS @ c
                sq, ii, surf = tree.squared_distance(v, f, points)
                di = np.sqrt(sq)
                u = (points - surf) / np.maximum(di[:, None], 1e-9)
                sd, jj = other.query(points)
                uu = (points - other.data[jj]) / np.maximum(sd[:, None], 1e-9)
                ve = RR @ c
                ac = QQ @ c
                speed = np.linalg.norm(ve, axis=1)
                xx = np.cross(ve, ac)
                ll = np.linalg.norm(xx, axis=1)
                nn = xx / np.maximum(ll[:, None], 1.0e-9)
                cur = ll / speed**3
                uv = (
                    np.cross(ac, nn) / speed[:, None] ** 3
                    - 3 * cur[:, None] * ve / speed[:, None] ** 2
                )
                ua = np.cross(nn, ve) / speed[:, None] ** 3
                flatten = lambda s: s.reshape(len(tc), -1)
                return np.r_[di - 0.366, sd - 0.713, 1 / 3.13 - cur], np.vstack(
                    (
                        flatten(SSv[:, :, None] * u[:, None, :]),
                        flatten(SSv[:, :, None] * uu[:, None, :]),
                        flatten(
                            -RRv[:, :, None] * uv[:, None, :]
                            - QQv[:, :, None] * ua[:, None, :]
                        ),
                    )
                )

            start = C[idx].ravel().copy()
            solve = minimize(
                lambda x: ((x - start) @ (x - start), 2 * (x - start)),
                start,
                jac=True,
                method="SLSQP",
                constraints=[
                    {
                        "type": "ineq",
                        "fun": lambda x: cj(x)[0],
                        "jac": lambda x: cj(x)[1],
                    }
                ],
                options={"maxiter": 90, "ftol": 1e-8},
            )
            print(
                "constrained last",
                solve.success,
                solve.message,
                cj(solve.x)[0].min(),
                flush=True,
            )
            if cj(solve.x)[0].min() > -1e-4:
                C[idx] = solve.x.reshape(-1, 3)
        t = np.linspace(0, 1, 1701)
        p = sp(t) @ C
        vel = sp(t, 1) @ C
        acc = sp(t, 2) @ C
        r = np.linalg.norm(vel, axis=1) ** 3 / np.maximum(
            np.linalg.norm(np.cross(vel, acc), axis=1), 1e-9
        )
        dd, ii, _ = tree.squared_distance(v, f, p)
        dst = np.sqrt(dd)
        step = np.linalg.norm(np.diff(p, axis=0), axis=1).max()
        pair = float(other.query(p)[0].min() - 0.65 - step) if other else None
        summary[pin] = {
            "length_mm": float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()),
            "minimum_radius_mm": float(r.min()),
            "minimum_solid_gap_mm": float(dst.min() - 0.325 - step / 2),
            "closest": labels[np.searchsorted(ends, ii[dst.argmin()], side="right")],
            "clearance_to_earlier_wires_mm": pair,
            "spline_controls": C.tolist(),
        }
        print(
            pin,
            summary[pin]["minimum_radius_mm"],
            summary[pin]["minimum_solid_gap_mm"],
            summary[pin]["closest"],
            pair,
            flush=True,
        )
        allprev.append(p)
        curves[pin] = p
    np.savez_compressed(P / "cad/internal.npz", **curves)
    (P / "review/wire-shape.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
