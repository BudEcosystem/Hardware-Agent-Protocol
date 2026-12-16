"""Free-space Bz at a Hall ring for a cube magnetized in the board plane."""

import numpy as np
from numpy.polynomial.legendre import leggauss


def bz(x, y, z, size=3.175, br=1.30):
    # Integrate the normal field from the magnetic charges at X=±size/2.
    h = size / 2
    value = np.zeros_like(np.asarray(x, dtype=float))
    for face in (-1, 1):
        for edge in (-1, 1):
            width = np.hypot(x - face * h, z - edge * h)
            value += (
                face
                * edge
                * (np.arcsinh((h - y) / width) - np.arcsinh((-h - y) / width))
            )
    return value * br / (4 * np.pi)


def quadrature_bz(x, y, z, size, br):
    h = size / 2
    nodes, weights = leggauss(24)
    sy, sz = np.meshgrid(nodes * h, nodes * h)
    result = 0.0
    for face in (-1, 1):
        dist = np.sqrt((x - face * h) ** 2 + (y - sy) ** 2 + (z - sz) ** 2)
        result += face * np.sum(np.outer(weights, weights) * (z - sz) / dist**3)
    return result * h**2 * br / (4 * np.pi)


def sweep(gap, size=3.175, offset=(0, 0), br=1.30, angle_deg=None):
    angle = np.deg2rad(np.arange(0, 360, 0.25) if angle_deg is None else angle_deg)
    c, s = np.cos(angle), np.sin(angle)
    fields = []
    for px, py in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        x, y = px - offset[0], py - offset[1]
        fields.append(bz(x * c + y * s, -x * s + y * c, -gap - size / 2, size, br))
    a, b = (fields[0] - fields[2]) / 2, (fields[1] - fields[3]) / 2
    inferred = np.unwrap(np.arctan2(-b, -a))
    error = np.rad2deg(inferred - angle)
    return 1000 * np.hypot(a, b), (error + 180) % 360 - 180


if __name__ == "__main__":
    for gap in (0.8, 1, 1.2, 1.4, 1.6, 1.8, 2.0):
        a, e = sweep(gap)
        print(gap, a.min(), a.max(), np.max(abs(e)))
