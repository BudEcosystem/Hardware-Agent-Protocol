"""Milimetre datums for the 20 conductors. Each route runs from its fork to its JST crimp."""

import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
HEAD = json.loads((HERE / "head-routing.json").read_text())
INTERFACE = json.loads(
    (HERE.parent / "objective-carrier/review/harness-interface.json").read_text()
)
A = np.array([0, -0.42, 0.9075])
A = A / np.linalg.norm(A)
F = np.column_stack(([1, 0, 0], np.cross(A, [1, 0, 0]), A))
ORIGIN = np.array([0.0, -14, 218.0])
WIRE_R = 0.4
# The lead centre leaves the component-side annulus, traverses a real 0.34 mm
# PTH, then runs on the back of the printed circuit board.
MPN = "Adafruit 30 AWG silicone stranded, nominal OD 0.80 mm"
COLORS = ("red", "blue", "black", "white")
NAMES = ("A", "K", "E", "C")
DY = np.array([-0.50, 0.50, 0.50, -0.50])
DZ = np.array([0.55, 0.55, -0.55, -0.55])
ROW = np.array([1.50, 0.50, -0.50, -1.50])


def world(p):
    return np.asarray(p) @ F.T + ORIGIN


def local(p):
    return (np.asarray(p) - ORIGIN) @ F


def length(p):
    return float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum())


def smooth(t):
    t = np.clip(t, 0, 1)
    return t**3 * (10 - 15 * t + 6 * t * t)


def path_join(*pieces):
    p = np.vstack(pieces)
    return p[np.r_[True, np.linalg.norm(np.diff(p, axis=0), axis=1) > 1e-6]]


def head_pad(channel, pin):
    a, k, e, c = [(-3.96, -1.1), (-3.96, 1.1), (3.96, 1.1), (3.96, -1.1)]
    u, v = (a, k, e, c)[pin]
    if channel == 4:
        return np.array([u, -54 + v, -14.8]), np.array([0, 0, 1.0])
    ang = np.deg2rad([-15, -7.5, 7.5, 15][channel])
    n = np.array([np.sin(ang), -np.cos(ang), 0])
    t = np.array([np.cos(ang), np.sin(ang), 0])
    return n * 42.6 + t * v + [0, 0, -18 - u], n


def head_curve(channel, pin, n=222):
    cp = np.array(HEAD["control_points_mm"][4 * channel + pin])
    knots = HEAD["knots"]
    degree = HEAD["order"]
    t = np.linspace(0, 1, n)
    i = np.clip(np.searchsorted(knots, t, side="right") - 1, degree, len(cp) - 1)
    d = np.stack([cp[i - degree + j] for j in range(degree + 1)], axis=1)
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            lo = np.array(knots)[i - degree + j]
            hi = np.array(knots)[i + 1 + j - r]
            alpha = (t - lo) / (hi - lo)
            d[:, j] = (1 - alpha[:, None]) * d[:, j - 1] + alpha[:, None] * d[:, j]
    return world(d[:, -1])


def main_section(x):
    x = np.asarray(x)
    start = world((34.0, -51.0, -9.0))
    t = np.clip((x - 43) / 100, 0, 1)
    y = start[1] + (4 - start[1]) * smooth(t)
    z = start[2] + (193 - start[2]) * smooth(t) - 7 * np.sin(np.pi * t) ** 2
    center = np.column_stack((x, y, z))
    # A slowly rolled flat loom remains perpendicular to its local tangent.
    dydx = (4 - start[1]) * 30 * t * t * (1 - t) ** 2 / 100
    dzdx = (
        (193 - start[2]) * 30 * t * t * (1 - t) ** 2 - 7 * np.pi * np.sin(2 * np.pi * t)
    ) / 100
    tangent = np.column_stack((np.ones(len(t)), dydx, dzdx))
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    y0 = np.column_stack((-dydx, np.ones(len(x)), np.zeros(len(x))))
    y0 /= np.linalg.norm(y0, axis=1)[:, None]
    z0 = np.cross(tangent, y0)
    roll = np.arctan2(F[2, 1], F[1, 1]) * (1 - smooth(t))
    ey = y0 * np.cos(roll[:, None]) + z0 * np.sin(roll[:, None])
    ez = z0 * np.cos(roll[:, None]) - y0 * np.sin(roll[:, None])
    return center, ey, ez


def main_wire(channel, pin):
    center, ey, ez = main_section(np.linspace(34, 145, 224))
    return center + ey * ((channel - 2) * 2.15 + DY[pin]) + ez * DZ[pin]


def breakout(channel, pin, lift=0):
    c = INTERFACE["headers"]["J" + str(channel + 1)]
    x = np.linspace(145, 206, 155)
    t = np.clip((x - 145) / 48, 0, 1)
    y_start = 4 + (channel - 2) * 2.15
    y = (
        y_start
        + (c["west_exit_xyz"][1] - y_start) * smooth(t)
        + DY[pin] * (1 + 0.22 * np.sin(np.pi * t)) * (1 - smooth((t - 0.45) / 0.53))
    )
    # Roll the 2 × 2 group into a 4-wire vertical stack before the notch.
    z_wire = DZ[pin] + (ROW[pin] - DZ[pin]) * smooth(t / 0.44)
    z = 193 + 2 * smooth(t) + z_wire * (1 + 0.30 * np.sin(np.pi * t))
    arch = np.where(x < 193, np.sin(np.pi * t) ** 2, 0)
    lift_shape = smooth(t)

    def make(amplitude, height):
        return np.column_stack((x, y, z + amplitude * arch + height * lift_shape))

    rest = make(11, 0)
    if lift == 0:
        return rest
    # Trade arch height for free displacement, with all copper paths conserved.
    target = length(rest)
    lo = 0.0
    hi = 20.0
    assert length(make(lo, lift)) < target < length(make(hi, lift))
    for _ in range(30):
        mid = (lo + hi) / 2
        if length(make(mid, lift)) > target:
            hi = mid
        else:
            lo = mid
    return make((lo + hi) / 2, lift)


def connector_wire(channel, pin, lift=0):
    h = INTERFACE["headers"]["J" + str(channel + 1)]
    x, y, z = h["contacts"][pin]["xyz"]
    high = 195 + ROW[pin] + lift
    a = np.linspace(0, np.pi / 2, 30)
    r = 6.5
    curve = np.column_stack(
        (x - r + r * np.sin(a), np.full(len(a), y), high - r + r * np.cos(a))
    )
    return path_join([[206, y, high]], curve, [[x, y, z + lift]])


def wire(channel, pin, lift=0):
    return path_join(
        head_curve(channel, pin),
        main_wire(channel, pin),
        breakout(channel, pin, lift),
        connector_wire(channel, pin, lift),
    )
