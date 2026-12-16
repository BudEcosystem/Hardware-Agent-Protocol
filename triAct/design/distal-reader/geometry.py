"""Source datums in installed world millimetres. Marker rows increase in the listed directions."""

import numpy as np

SOURCES = {
    "iris": dict(
        ids=(10, 11, 12, 13),
        centres=(
            (13, -57, 113.4),
            (36, -57, 113.4),
            (23, -46, 113.4),
            (41, -41, 113.4),
        ),
        right=(1, 0, 0),
        down=(0, 1, 0),
        eye=(21, -90, 70),
        aim=(24, -51, 113.4),
        board=(1, 0, 0),
    ),
    "beam": dict(
        ids=(20, 21, 22, 23),
        centres=((36, -33, 277), (55, -33, 277), (35, -33, 264), (55, -33, 258)),
        right=(1, 0, 0),
        down=(0, 0, -1),
        eye=(65, -91, 265),
        aim=(43, -33, 270),
        board=(0, 0, 1),
    ),
}
SIDE = 4.0
QUIET = 0.8


def uvw(station):
    k = SOURCES[station]
    eye = np.array(k["eye"], dtype=float)
    n = np.asarray(k["aim"]) - eye
    n /= np.linalg.norm(n)
    u = np.asarray(k["board"]) - n * np.dot(k["board"], n)
    u /= np.linalg.norm(u)
    return eye, u, np.cross(n, u), n


def world(station, u, v, w):
    e, a, b, c = uvw(station)
    return e + a * u + b * v + c * w
