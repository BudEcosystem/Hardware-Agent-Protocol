"""Route simultaneous independent sensor cables through the full installed workstation."""

from pathlib import Path
import json, sys
import numpy as np
from scipy.interpolate import BSpline
from scipy.optimize import minimize
from scipy.spatial import cKDTree
from wires import E, D
from world import World

P = Path(__file__).resolve().parent
NAMES = [
    "Focus • fine",
    "Focus • coarse",
    "Stage X",
    "Stage Y",
    "Nosepiece index",
    "Illumination level",
    "Aperture iris",
    "Optical path selector",
    "Condenser height",
]
# The rack is behind the hub. Cable entry is the near end of each independently
# identified bridge; rear USB and the detachable rack remain serviceable.
SLOTS = [3, 1, 6, 7, 5, 8, 2, 4, 0]


def terminal(i):
    return np.array([345.0, 135.0 + 14.0 * SLOTS[i], 32.0])


GUIDES = [
    [(110, 67, 152), (120, 95, 128), (133, 120, 48), (146, 145, 11), (174, 158, 8)],
    [
        (-110, 85, 152),
        (-116, 127, 112),
        (-108, 155, 40),
        (-77, 173, 10),
        (20, 174, 8),
        (142, 174, 8),
    ],
    [
        (143, -64, 94),
        (164, -38, 72),
        (169, 16, 36),
        (157, 79, 12),
        (154, 128, 9),
        (184, 153, 8),
    ],
    [
        (165, -33, 80),
        (177, -4, 62),
        (171, 51, 31),
        (158, 109, 12),
        (164, 140, 9),
        (196, 151, 8),
    ],
    [
        (105, -87, 225),
        (135, -83, 217),
        (151, -23, 187),
        (151, 47, 143),
        (149, 100, 66),
        (157, 138, 15),
        (187, 151, 8),
    ],
    [
        (123, -165, 42),
        (156, -176, 32),
        (175, -140, 21),
        (180, -64, 14),
        (178, 35, 12),
        (170, 113, 10),
        (188, 139, 8),
    ],
    [
        (-81, 143, 210),
        (-105, 177, 168),
        (-107, 185, 76),
        (-98, 195, 22),
        (2, 183, 9),
        (140, 167, 8),
    ],
    [
        (61, 151, 276),
        (85, 174, 250),
        (98, 178, 160),
        (105, 169, 63),
        (125, 158, 11),
        (172, 157, 8),
    ],
    [
        (-81, -73, 76),
        (-102, -82, 60),
        (-120, -56, 43),
        (-127, 36, 28),
        (-126, 122, 20),
        (-104, 169, 14),
        (-18, 190, 8),
        (137, 182, 8),
    ],
]


def mincloud(line, other):
    if not len(other):
        return np.full(len(line), 1.0e3), np.zeros_like(line)
    d, i = other.query(line)
    return d, other.data[i]


def spacing(pts, dist=18):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    t = np.linspace(0, s[-1], int(np.ceil(s[-1] / dist)) + 1)
    return np.vstack([np.interp(t, s, pts[:, i]) for i in range(3)]).T


def solve(w, n, old):
    i = NAMES.index(n)
    mat = np.array(w.s["stations"][n])
    end = terminal(i)
    start = (mat @ np.r_[E + D * 4.0, 1])[:3]
    di = mat[:3, :3] @ D
    de = np.array([1.0, 0.0, 0.0])
    initial = [g for g in GUIDES[i] if g[0] < 150 and g[1] < 165]
    if i in (1, 6, 8):
        initial = [g for g in GUIDES[i] if g[0] < -18]
        rear = [
            (-40, 201 + 3 * i, 20 + i),
            (46, 201 + 3 * i, 19 + i),
            (128, 200 + 3 * i, 17 + i),
        ]
    else:
        if i in (2, 3, 5):
            initial = [g for g in GUIDES[i] if g[1] < 112]
        rear = [
            (157 + 1.5 * i, 142, 32 + 2.5 * i),
            (155 + i, 178, 23 + 1.5 * i),
            (178, 199 + 3 * i, 15 + i),
        ]
    if i == 6:
        initial = [(-12, 147, 214), (0, 180, 176), (-5, 196, 82), (-2, 204, 29)]
        rear = [(50, 219, 20), (129, 219, 21)]
    way = np.array(
        [
            start,
            start + di * 30.0,
            *initial,
            *rear,
            (247, 201 + 3 * i, 12 + 1.7 * i),
            (296, 177 + 5 * SLOTS[i], 22 + 1.1 * i),
            end - de * 29,
            end,
        ]
    )
    control = spacing(way, 14.0)
    control[0] = start
    control[1] = start + di * 6
    control[2] = start + di * 13
    control[-1] = end
    control[-2] = end - de * 6
    control[-3] = end - de * 13
    # Clearance starts outside the radius-26 shell and ends at the cable-to-GH
    # connector datum. New rack parts are independently checked at assembly.
    margin = 35.0
    region_lo = control.min(0) - margin
    region_hi = control.max(0) + margin
    field = w.index(
        region_lo,
        region_hi,
        lambda name, root: not root
        or not any(
            k in name
            for k in (
                "Winding",
                "winding",
                "Solder bridge",
                "JST",
                "Pad ",
                "Crimp",
                "0603",
                "terminal molding",
            )
        ),
    )
    K = len(control)
    knots = np.r_[np.zeros(3), np.linspace(0, 1, K - 2), np.ones(3)]
    sp = BSpline(knots, np.eye(K), 3)
    tt = np.linspace(
        0, 1, max(80, int(np.linalg.norm(np.diff(control, axis=0), axis=1).sum() / 1.8))
    )
    S = sp(tt)
    R = sp(tt, 1)
    Q = sp(tt, 2)
    rest = control.copy()
    idx = np.arange(3, K - 3)
    other = cKDTree(old) if len(old) else None

    def fn(flat):
        a = control.copy()
        a[idx] = flat.reshape(-1, 3)
        p = S @ a
        d, nearest, _ = field.query(p)
        v = (p - nearest) / np.maximum(d[:, None], 0.00001)
        ed = np.minimum(d - 3.1, 0)
        cost = 45.0 * np.dot(ed, ed)
        g = S.T @ ((90.0 * ed)[:, None] * v)
        if other is not None:
            cd, ii = other.query(p)
            en = np.minimum(cd - 4.2, 0)
            norm = (p - other.data[ii]) / np.maximum(cd[:, None], 1e-6)
            cost += 45 * np.dot(en, en)
            g += S.T @ ((90 * en)[:, None] * norm)
        # Bound curvature by the 15 mm first-article cable bend target.
        vel = R @ a
        acc = Q @ a
        vnorm = np.maximum(np.linalg.norm(vel, axis=1), 0.1)
        perp = np.cross(vel, acc)
        unit = perp / np.maximum(np.linalg.norm(perp, axis=1)[:, None], 1e-9)
        bend = np.linalg.norm(perp, axis=1) / vnorm**3
        over = np.maximum(bend - 1 / 17.0, 0)
        cost += 1.5e5 * np.dot(over, over)
        g += R.T @ (
            (3e5 * over)[:, None]
            * (
                np.cross(acc, unit) / vnorm[:, None] ** 3
                - 3 * bend[:, None] * vel / vnorm[:, None] ** 2
            )
        )
        g += Q.T @ ((3e5 * over)[:, None] * np.cross(unit, vel) / vnorm[:, None] ** 3)
        desk = np.minimum(p[:, 2] - 2.65, 0)
        cost += 30 * np.dot(desk, desk)
        g[:, 2] += S.T @ (60 * desk)
        # Fair the control polygon, penalising changes of direction on the
        # physical scale; exact minimum radius is measured after interpolation.
        dd = a[:-2] - 2 * a[1:-1] + a[2:]
        cc = 0.055
        cost += cc * (dd * dd).sum()
        g[:-2] += 2 * cc * dd
        g[1:-1] -= 4 * cc * dd
        g[2:] += 2 * cc * dd
        drift = a - rest
        cost += 0.00065 * (drift * drift).sum()
        g += 0.0013 * drift
        return cost, g[idx].ravel()

    ans = minimize(
        fn,
        control[idx].ravel(),
        jac=True,
        method="L-BFGS-B",
        options={"maxiter": 185, "ftol": 1e-8, "maxls": 25},
    )
    control[idx] = ans.x.reshape(-1, 3)
    ts = np.linspace(0, 1, 4001)
    p = sp(ts) @ control
    vel = sp(ts, 1) @ control
    acc = sp(ts, 2) @ control
    radius = np.linalg.norm(vel, axis=1) ** 3 / np.maximum(
        np.linalg.norm(np.cross(vel, acc), axis=1), 1.0e-12
    )
    d, cl, ix = field.query(p)
    who = field.names[ix[d.argmin()]]
    ds = np.linalg.norm(np.diff(p, axis=0), axis=1)
    pair = 999.0 if other is None else float(other.query(p)[0].min() - 3.0)
    receipt = {
        "station": n,
        "termination": end.tolist(),
        "gland_datum": start.tolist(),
        "min_radius_mm": float(radius.min()),
        "min_radius_point": p[radius.argmin()].tolist(),
        "min_solid_gap_mm": float(d.min() - 1.5 - ds.max() / 2),
        "closest": who,
        "closest_point": p[d.argmin()].tolist(),
        "cable_to_prior_cables_nominal_mm": pair,
        "length_mm": float(ds.sum()),
        "points": control.tolist(),
    }
    print(
        n,
        {
            k: receipt[k]
            for k in [
                "min_radius_mm",
                "min_solid_gap_mm",
                "closest",
                "cable_to_prior_cables_nominal_mm",
                "length_mm",
            ]
        },
        flush=True,
    )
    return p, receipt


def run(directory):
    w = World(directory)
    old = []
    records = {}
    cached = (
        json.loads((directory / "routes.json").read_text())
        if len(sys.argv) > 2 and (directory / "routes.json").exists()
        else {}
    )
    for i in [0, 1, 2, 3, 4, 5, 6, 7, 8]:
        n = NAMES[i]
        if n in cached and str(i + 1) not in sys.argv[2:]:
            report = cached[n]
            p = np.load(directory / f"route-{i + 1}.npy")
        else:
            p, report = solve(w, n, np.concatenate(old) if old else [])
        old.append(p[::2])
        records[n] = report
        (directory / "routes.json").write_text(
            json.dumps(records, indent=2, ensure_ascii=False) + "\n"
        )
        np.save(directory / f"route-{i + 1}.npy", p)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
