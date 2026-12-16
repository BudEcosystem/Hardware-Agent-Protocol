"""Five tagged static ETFE conductors between the sensor card and the five separate pod lands."""

from pathlib import Path
import json
import numpy as np

P = Path(__file__).resolve().parent
NETS = ("ENG_LED", "ENG_RAW", "GND", "REL_RAW", "REL_LED")
COLORS = (
    (0.73, 0.24, 0.14),
    (0.74, 0.62, 0.20),
    (0.12, 0.13, 0.14),
    (0.26, 0.50, 0.29),
    (0.19, 0.35, 0.56),
)
R = 0.325


def bezier(i, t):
    A, B, az, el = json.loads((P / "cad/wire-controls.json").read_text())[i]
    h = np.array([12.85, 10.45, 29.70 + 1.15 * i])
    m = np.array([16.0, 7.70 + 1.40 * i, 39.49])
    endt = np.array([np.cos(az) * np.cos(el), np.sin(az) * np.cos(el), np.sin(el)])
    c = np.array([h, h + [0, A, 0], m - B * endt, m])
    t = np.atleast_1d(t)[:, None]
    b = (
        (1 - t) ** 3 * c[0]
        + 3 * (1 - t) ** 2 * t * c[1]
        + 3 * (1 - t) * t * t * c[2]
        + t**3 * c[3]
    )
    v = (
        3 * (1 - t) ** 2 * (c[1] - c[0])
        + 6 * t * (1 - t) * (c[2] - c[1])
        + 3 * t * t * (c[3] - c[2])
    )
    a = 6 * (1 - t) * (c[2] - 2 * c[1] + c[0]) + 6 * t * (c[3] - 2 * c[2] + c[1])
    return b, v, a


def path(i):
    b, v, _ = bezier(i, np.linspace(0, 1, 161))
    return np.vstack((b[0] - [0, 0.40, 0], b))


def tube(name, points, r):
    direction = np.gradient(points, axis=0)
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    # Parallel-transport the first normal through each gently curved section.
    norm = np.array([1.0, 0, 0])
    vs = []
    f = []
    N = 16
    for k, (c, d) in enumerate(zip(points, direction)):
        norm -= norm.dot(d) * d
        norm /= np.linalg.norm(norm)
        other = np.cross(d, norm)
        for j in range(N):
            a = 2 * np.pi * j / N
            vs.append(c + r * (np.cos(a) * norm + np.sin(a) * other))
        if k:
            for j in range(N):
                i = (k - 1) * N + j
                h = (k - 1) * N + (j + 1) % N
                f.extend(((i, h, h + N), (i, h + N, i + N)))
    for j in range(1, N - 1):
        f.extend(
            (
                (0, j + 1, j),
                (
                    (len(points) - 1) * N,
                    (len(points) - 1) * N + j,
                    (len(points) - 1) * N + j + 1,
                ),
            )
        )
    return np.array(vs), np.array(f)


def ellipsoid(c, r):
    t = np.arange(24) * 2 * np.pi / 24
    v = [np.asarray(c) + np.array(r) * [0, 0, -1]]
    f = []
    for lat in np.linspace(-np.pi / 2, np.pi / 2, 13)[1:-1]:
        v.extend(
            np.asarray(c)
            + np.array(r)
            * np.column_stack(
                (
                    np.cos(lat) * np.cos(t),
                    np.cos(lat) * np.sin(t),
                    np.full(24, np.sin(lat)),
                )
            )
        )
    hi = len(v)
    v.append(np.asarray(c) + np.array(r) * [0, 0, 1])
    for j in range(24):
        k = (j + 1) % 24
        f.append([0, 1 + k, 1 + j])
        for u in range(10):
            a = 1 + u * 24
            f.extend(([a + j, a + k, a + 24 + k], [a + j, a + 24 + k, a + 24 + j]))
        f.append([hi, hi - 24 + j, hi - 24 + k])
    return np.array(v), np.array(f)


def add_to_blend():
    import bpy
    from native import make_obj, mat

    gr = list(
        bpy.data.objects[
            "LP | Cartridge | Seat with four-way lead comb"
        ].users_collection
    )
    zn = mat("solder", (0.57, 0.60, 0.61), 0.79)
    cu = mat("tinned copper", (0.69, 0.67, 0.60), 0.68)
    out = []
    for i, n in enumerate(NETS):

        def new(role, mesh, material):
            o = make_obj(
                "CR | Wire " + str(i + 1) + " " + n + " " + role, *mesh, material, gr
            )
            o["pickup_wire_net"] = n
            out.append(o)

        pts = path(i)
        ds = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
        ids = np.flatnonzero((ds > 0.93) & (ds < ds[-1] - 0.77))
        new("ETFE", tube(n, pts[ids[0] : ids[-1] + 1], R), mat(n, COLORS[i], 0.02))
        new("head strand", tube(n, pts[: ids[0] + 1], 0.145), cu)
        new("main strand", tube(n, pts[ids[-1] :], 0.145), cu)
        z = 29.70 + 1.15 * i
        y = 7.70 + 1.40 * i
        new("head tin", ellipsoid((13.025, 10.25, z), (0.175, 0.40, 0.235)), zn)
        new("main tin", ellipsoid((16.0, y, 39.63), (0.39, 0.34, 0.21)), zn)
    return out
