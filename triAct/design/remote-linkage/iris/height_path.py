"""Fixed-length sheath deformation between two independently registered terminations."""

from pathlib import Path
import json
import numpy as np

BASE = np.array(json.loads(Path(__file__).with_name("sheath.json").read_text()))
HEIGHT_RANGE = (-2.0, 2.0)
T, W = np.polynomial.legendre.leggauss(40)
T = (T + 1) / 2
W = W / 2


def length(path):
    a, b, c, d = path.transpose(1, 0, 2)
    t = T[:, None, None]
    v = 3 * ((1 - t) ** 2 * (b - a) + 2 * t * (1 - t) * (c - b) + t**2 * (d - c))
    return float(np.sum(W[:, None] * np.linalg.norm(v, axis=2)))


def shifted(height, bow):
    p = BASE.copy()
    # Both distal control points move with the optical carrier; its exit direction is fixed.
    p[-1, 2:, 2] += height
    # Translate the rear bow with both adjacent handles, preserving the tangent at the join.
    p[0, 2:, 1] += bow
    p[1, :2, 1] += bow
    return p


def matched(height):
    if not HEIGHT_RANGE[0] <= height <= HEIGHT_RANGE[1]:
        raise ValueError("AX09 requires a qualified height within ±2 mm")
    target = length(BASE)
    a, b = -8.0, 8.0
    assert length(shifted(height, a)) < target < length(shifted(height, b))
    for _ in range(47):
        m = (a + b) / 2
        if length(shifted(height, m)) < target:
            a = m
        else:
            b = m
    return shifted(height, (a + b) / 2)


def native_path(height):
    """The actual exported two shape keys interpolate linearly from neutral to each extreme."""
    if not HEIGHT_RANGE[0] <= height <= HEIGHT_RANGE[1]:
        raise ValueError("AX09 height outside ±2 mm")
    extreme = 2.0 if height >= 0 else -2.0
    return BASE + (matched(extreme) - BASE) * (height / extreme)
