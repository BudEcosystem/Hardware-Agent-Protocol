"""Six independently landed sensor cores inside the pod, with a shared radial jacket exit."""

from pathlib import Path
import numpy as np


P = Path(__file__).resolve().parent
E = np.array([-12.0, np.sqrt(26**2 - 12**2), 28.0])
D = E.copy()
D[2] = 0
D /= 26
PIN = ["3V3", "RTN", "SDA0", "SCL0", "SDA1", "SCL1"]


def mesh(points, r, sides=12):
    pts = np.asarray(points)
    d = np.gradient(pts, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None]
    v = []
    ref = np.array([0.0, 0.0, 1.0])
    side = np.cross(d[0], ref)
    if np.linalg.norm(side) < 0.1:
        side = np.cross(d[0], [1.0, 0.0, 0.0])
    for a, p in zip(d, pts):
        side -= a * np.dot(side, a)
        side /= np.linalg.norm(side)
        b = np.cross(a, side)
        q = np.arange(sides) * 2 * np.pi / sides
        v.extend(p + r * (np.cos(q)[:, None] * side + np.sin(q)[:, None] * b))
    f = []
    for i in range(len(pts) - 1):
        for j in range(sides):
            aa = i * sides + j
            bb = i * sides + (j + 1) % sides
            f.extend([(aa, bb, aa + sides), (bb, bb + sides, aa + sides)])
    for j in range(1, sides - 1):
        f.extend(
            [
                (0, j + 1, j),
                (
                    (len(pts) - 1) * sides,
                    (len(pts) - 1) * sides + j,
                    (len(pts) - 1) * sides + j + 1,
                ),
            ]
        )
    return np.asarray(v), np.array(f)
