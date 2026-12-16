"""Millimetre cable geometry shared by the editable assembly and reopened fit checks."""

import math
import numpy as np

HUB = np.array([358.0, 55.2, 123.0])
TRAY = np.array([-384.0, 32.0, 16.0])
HUB_GLAND = 57.3
TRAY_GLAND = 59.7
RADIUS = 132.0
WIRE_OD = 7.3

# Outsider viewing a socket, key at 6 o'clock. Actual metric pin pitch is a
# drawing-scaled study assumption; electrical numbering follows the vendor drawing.
FEMALE = [(-3.03, -1.75), (-3.03, 1.75), (0, 3.5), (3.03, 1.75), (3.03, -1.75), (0, 0)]
PINS = {"Hub": FEMALE, "Tray": [(-u, v) for u, v in FEMALE]}
U = {"Hub": np.array([-1.0, 0.0, 0.0]), "Tray": np.array([0.0, -1.0, 0.0])}
N = {"Hub": np.array([0.0, 1.0, 0.0]), "Tray": np.array([-1.0, 0.0, 0.0])}
Z = np.array([0.0, 0.0, 1.0])
ORIGIN = {"Hub": HUB, "Tray": TRAY}


def xyz(end, u, v, t):
    return ORIGIN[end] + u * U[end] + v * Z + t * N[end]


def smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * t * (10 + t * (-15 + 6 * t))


def route(withdraw_h=0.0, withdraw_t=0.0, step=0.65):
    """Round three right-angle corners and use broad easing to approach the bench.

    Withdrawal transfers excess length into the long rear bow. Its two straight
    legs each grow by half the sum of the two withdrawal distances.
    """
    x0 = HUB[0]
    x1 = -598.0
    y1 = TRAY[1]
    rr = RADIUS

    def placed(back):
        start = HUB[1] + HUB_GLAND + withdraw_h
        end = TRAY[0] - TRAY_GLAND - withdraw_t
        chunks = []

        def segment(length, fn):
            n = max(1, math.ceil(length / step))
            chunks.append(fn(np.linspace(0, 1, n + 1))[:-1])

        def line(a, b):
            a, b = np.array(a), np.array(b)
            segment(np.linalg.norm(b - a), lambda t: a + (b - a) * t[:, None])

        def arc(cx, cy, a, b):
            def points(t):
                theta = a + (b - a) * t
                return np.column_stack((cx + rr * np.cos(theta), cy + rr * np.sin(theta)))

            segment(abs(b - a) * rr, points)

        line((x0, start), (x0, back - rr))
        arc(x0 - rr, back - rr, 0, math.pi / 2)
        line((x0 - rr, back), (x1 + rr, back))
        arc(x1 + rr, back - rr, math.pi / 2, math.pi)
        line((x1, back - rr), (x1, y1 + rr))
        arc(x1 + rr, y1 + rr, math.pi, 1.5 * math.pi)
        line((x1 + rr, y1), (end, y1))
        pts = np.vstack([*chunks, [[end, y1]]])
        ss = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
        # Profile anchored to the cable, with straight entries and flat bench run.
        z = (
            3.85
            + (HUB[2] - 3.85) * (1 - smooth((ss - 14.0) / 470.0))
            + (TRAY[2] - 3.85) * (1 - smooth((ss[-1] - ss - 14.0) / 156.0))
        )
        return np.column_stack((pts, z))

    return placed(321.0 + (withdraw_h + withdraw_t) / 2)


def rounded(points, radius):
    """Circular fillets between straight wire runs, with radius reduced only if endpoints constrain it."""
    pts = np.asarray(points, float)
    out = [pts[0]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        u = (b - a) / np.linalg.norm(b - a)
        v = (c - b) / np.linalg.norm(c - b)
        ang = math.acos(np.clip(np.dot(u, v), -1, 1))
        if ang < 1e-6:
            continue
        maxset = min(np.linalg.norm(b - a) * 0.48, np.linalg.norm(c - b) * 0.48)
        R = min(radius, maxset / math.tan(ang / 2))
        e = b - R * math.tan(ang / 2) * u
        side = (v - u * math.cos(ang)) / math.sin(ang)
        for s in np.linspace(0, ang, math.ceil(R * ang / 0.4) + 1):
            out.append(e + R * (u * math.sin(s) + side * (1 - math.cos(s))))
    return np.array(out + [pts[-1]])


def tray_line(pin):
    """Route each insulated tail from its actual DIN cup to a VH contact or the retained WAGO wire."""
    u, v = PINS["Tray"][pin - 1]
    dy = -u
    z = 16 + v
    points = []

    def line(p):
        points.append(np.asarray(p))

    def arc(center, uv, wv, rad, angle):
        center = np.asarray(center)
        a = np.asarray(uv)
        b = np.asarray(wv)
        for q in np.linspace(0, angle, 80)[1:]:
            line(center + rad * (a * math.cos(q) + b * math.sin(q)))

    r1 = 17.5 + dy
    r2 = 17.5 - dy
    line((TRAY[0] + 9.55, 32.0 + dy, z))
    line((-370, 32 + dy, z))
    arc((-370, 14.5, z), (0, 1, 0), (1, 0, 0), r1, math.pi / 2)
    cy = -17.5 if pin == 2 else -13.5
    line((-370 + r1, cy, z))
    arc((-335, cy, z), (-1, 0, 0), (0, -1, 0), r2, math.pi / 2)
    y = cy - r2
    if pin <= 2:
        # Match the existing WAGO incoming segment at its original tangent.
        xp, yp, zp = (-321.0, -18.0, 30.0) if pin == 1 else (-319.3, -18.0, 30.0)
        slope = 1.39 / 8.35 if pin == 1 else 1.26 / 2.84
        theta = math.atan(slope)
        peak = 37 if pin == 1 else 39
        r4 = (yp - y - (peak - zp) * slope) / (1 + math.cos(theta) + math.sin(theta) * slope)
        r3 = 7.2
    else:
        xp = -322.0 + (pin - 1) * 3.96
        yp = 12.0
        peak = 64.0
        r3 = 16.3 + v
        r4 = (yp - y) / 2
        theta = 0
        zp = 60.25
    line((xp - r3, y, z))
    arc((xp - r3, y, z + r3), (0, 0, -1), (1, 0, 0), r3, math.pi / 2)
    line((xp, y, peak))
    arc((xp, y + r4, peak), (0, -1, 0), (0, 0, 1), r4, math.pi - theta)
    line((xp, yp, zp))
    return np.array(points)


def wago_branch(pin, destination):
    """Continuous strain-relieved AWG24 routes from unchanged clamp locations."""
    j = pin - 1
    z = 39.2 + 8.9 * j
    r = 6.65
    if destination == "J3":
        x = -317.0
        xp = -291.3 + 2 * j
        if j == 0:
            return rounded(
                [
                    [x, 131.68, z],
                    [x, 155, z],
                    [x, 155, 69],
                    [xp, 155, 69],
                    [xp, 132.4, 69],
                    [xp, 132.4, 52.72],
                ],
                r,
            )
        theta = math.radians(30)
        y0 = 133.8
        rhead = 12.0
        yaw = 0.18
        dy = math.sqrt(1 - yaw * yaw)
        head = [[x, 131.68, z]] + [
            [
                x + (y0 - 131.68 + rhead * math.sin(q)) * yaw,
                131.68 + (y0 - 131.68 + rhead * math.sin(q)) * dy,
                z + rhead * (1 - math.cos(q)),
            ]
            for q in np.linspace(0, theta, 45)
        ]
        move = (172.0 - head[-1][1]) / dy
        zhigh = head[-1][2] + move * math.tan(theta)
        path = rounded(
            [
                head[-1],
                [head[-1][0] + move * yaw, 172.0, zhigh],
                [xp, 172.0, zhigh],
                [xp, 132.4, zhigh],
                [xp, 132.4, 52.72],
            ],
            r,
        )
        return np.vstack([head[:-1], path])
    # The bends retain the incoming locations at both the WAGO and front lip.
    x = -328.6
    xp = -321.0 + 1.7 * j
    zin = 17.0 + 7 * j
    slope = (1.39 / 8.35, 1.26 / 2.84)[j]
    phi = math.pi / 2 - math.atan(slope)
    span = 30 - zin - r * (1 - math.cos(phi))
    y0 = -18 + span * slope + r * math.sin(phi)
    # Separate the two WAGO feedthroughs in both X and Y.
    yb = 161.0 if j else 146.8
    head = [[x, 131.68, z]]
    rise = 0
    if j:
        theta = math.pi / 6
        head.extend(
            [x, 133.6 + 12 * math.sin(q), z + 12 * (1 - math.cos(q))]
            for q in np.linspace(0, theta, 42)
        )
        rise = math.tan(theta)
    zrear = head[-1][2] + (yb - head[-1][1]) * rise
    path = rounded(
        [
            head[-1],
            [x, yb, zrear],
            [x, yb, zin],
            [-336.0, 123.0, zin],
            [-336.0, 22.0, zin],
            [xp, 2.0, zin],
            [xp, y0, zin],
        ],
        r,
    )
    path = np.vstack([*head[:-1], path])
    arc = [
        [xp, y0 - r * math.sin(q), zin + r * (1 - math.cos(q))] for q in np.linspace(0, phi, 60)[1:]
    ]
    return np.vstack([path, arc, [[xp, -18.0, 30.0]]])
