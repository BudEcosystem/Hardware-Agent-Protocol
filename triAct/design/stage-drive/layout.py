"""T2.5 stage-first-article geometry; planar length in mm, zero on the lower strand."""

import math
import numpy as np

PITCH = 2.5
AXES = {
    "AX03": dict(
        knob=(63.0, -21.0),
        remote=(85.0, -70.0),
        z=131.0,
        teeth=32,
        loop=76,
        od=24.95,
        knob_od=20.0,
        side=1,
    ),
    "AX04": dict(
        knob=(63.0, -21.0),
        remote=(113.0, -6.0),
        z=111.0,
        teeth=30,
        loop=73,
        od=23.35,
        knob_od=18.0,
        side=-1,
    ),
}


class Drive:
    def __init__(self, axis):
        data = AXES[axis]
        self.axis = axis
        self.__dict__.update(data)
        self.o = np.asarray(self.knob)
        self.d = np.asarray(self.remote)
        self.C = np.linalg.norm(self.d - self.o)
        self.e = (self.d - self.o) / self.C
        self.n = self.side * np.array([-self.e[1], self.e[0]])
        self.r = self.teeth * PITCH / (2 * math.pi)
        self.tip = self.od / 2
        self.land = self.tip - self.r + 0.035  # small nominal clearance at pulley lands
        self.back = self.land + 0.6
        self.ri = 9.5 + self.back
        self.L = self.loop * PITCH
        lo, hi = 0.0, 0.85
        for _ in range(55):
            a = (lo + hi) / 2
            y, h, L = self.for_angle(a)
            if L < self.L:
                lo = a
            else:
                hi = a
        self.angle = (lo + hi) / 2
        self.y, self.free, self.actual = self.for_angle(self.angle)
        assert abs(self.actual - self.L) < 1e-8
        self.idler = self.world(np.array([self.C / 2, self.y]))
        self.segs = np.array(
            [
                self.C,
                self.r * (math.pi + self.angle),
                self.free,
                2 * self.ri * self.angle,
                self.free,
                self.r * (math.pi + self.angle),
            ]
        )
        self.stations = np.r_[0, np.cumsum(self.segs)]

    def for_angle(self, a):
        y = (self.r + self.ri - self.C / 2 * math.sin(a)) / math.cos(a)
        span = self.C / 2 * math.cos(a) - y * math.sin(a)
        return y, span, self.C + 2 * span + 2 * self.r * (math.pi + a) + 2 * self.ri * a

    def world(self, p):
        p = np.asarray(p)
        return self.o + p[..., 0, None] * self.e + p[..., 1, None] * self.n

    def sample(self, s, offset=0):
        # Positive offset is on the smooth back, including the inside of the reverse wrap.
        s = np.asarray(s) % self.L
        i = np.searchsorted(self.stations[1:], s, side="right").clip(0, 5)
        u = s - self.stations[i]
        p = np.empty(s.shape + (2,))
        n = np.empty_like(p)
        for j in range(6):
            use = i == j
            if not np.any(use):
                continue
            q = u[use]
            if j in (0, 2, 4):
                if j == 0:
                    theta = 0
                    start = [0, -self.r]
                elif j == 2:
                    theta = math.pi + self.angle
                    start = [
                        self.C - self.r * math.sin(self.angle),
                        self.r * math.cos(self.angle),
                    ]
                else:
                    theta = math.pi - self.angle
                    start = [
                        self.C / 2 - self.ri * math.sin(self.angle),
                        self.y - self.ri * math.cos(self.angle),
                    ]
                t = np.array([math.cos(theta), math.sin(theta)])
                p[use] = np.array(start) + q[:, None] * t
                n[use] = [t[1], -t[0]]
            else:
                if j == 1:
                    c = [self.C, 0]
                    theta = -math.pi / 2 + q / self.r
                    r = self.r
                    sg = 1
                elif j == 3:
                    c = [self.C / 2, self.y]
                    theta = -math.pi / 2 + self.angle - q / self.ri
                    r = self.ri
                    sg = -1
                else:
                    c = [0, 0]
                    theta = math.pi / 2 - self.angle + q / self.r
                    r = self.r
                    sg = 1
                direction = np.column_stack((np.cos(theta), np.sin(theta)))
                p[use] = c + r * direction
                n[use] = sg * direction
        return p + np.asarray(offset)[..., None] * n


def rounded_loop(points, radii, n=4):
    """Tangent fillets on a closed polygon, used for the 2-D belt and tooth drawings."""
    points = np.array(points, float)
    result = []
    for i, b in enumerate(points):
        radius = radii[i]
        if radius == 0:
            result.append(b)
            continue
        u = points[i - 1] - b
        v = points[(i + 1) % len(points)] - b
        u /= np.linalg.norm(u)
        v /= np.linalg.norm(v)
        a = math.acos(np.clip(u @ v, -1, 1)) / 2
        tangent = radius / math.tan(a)
        A = b + u * tangent
        B = b + v * tangent
        c = b + (u + v) / np.linalg.norm(u + v) * radius / math.sin(a)
        first = math.atan2(*(A - c)[::-1])
        last = math.atan2(*(B - c)[::-1])
        delta = (last - first + math.pi) % (2 * math.pi) - math.pi
        aa = np.linspace(first, first + delta, n + 1)
        result.extend(c + radius * np.column_stack((np.cos(aa), np.sin(aa))))
    return np.array(result)


def gear(g, phase):
    # Nominal standard-space dimensions. Effective supplier flank governs the received stock.
    half = 0.915
    root = half - math.tan(math.radians(25))
    # Unwrap at the tip cylinder. Round the sharp reference corners before polar mapping.
    path = rounded_loop(
        [
            [-2, 0],
            [-half, 0],
            [-root, -1],
            [root, -1],
            [half, 0],
            [2, 0],
            [2, -2],
            [-2, -2],
        ],
        [0, 0.20, 0.30, 0.30, 0.20, 0, 0, 0],
    )
    q = path[1:-3]
    p = []
    for i in range(g.teeth):
        a = phase + 2 * math.pi * i / g.teeth + q[:, 0] / g.tip
        p.extend((g.tip + q[:, 1, None]) * np.column_stack((np.cos(a), np.sin(a))))
    return np.array(p)


def profiles(g, phase=0):
    pitch = PITCH
    bot = 0.75 - 0.7 * math.tan(math.radians(20))
    tooth = rounded_loop(
        [
            [-pitch / 2, 0],
            [-0.75, 0],
            [-bot, -0.7],
            [bot, -0.7],
            [0.75, 0],
            [pitch / 2, 0],
            [pitch / 2, 1],
            [-pitch / 2, 1],
        ],
        [0, 0.2, 0.2, 0.2, 0.2, 0, 0, 0],
    )
    tooth = tooth[1:-3]
    k = np.arange(g.loop)
    s = (k[:, None] * pitch + tooth[:, 0] + phase).ravel()
    inner = g.sample(s, g.land + np.tile(tooth[:, 1], g.loop))
    outer = g.sample(np.linspace(0, g.L, math.ceil(g.L / 0.32), endpoint=False), g.back)
    a = -math.pi / 2 + phase / g.r
    b = -math.pi / 2 + (phase - g.C) / g.r
    return outer, inner, gear(g, a), gear(g, b) + [g.C, 0]


if __name__ == "__main__":
    for axis in AXES:
        d = Drive(axis)
        print(
            axis,
            d.C,
            d.idler,
            d.y,
            np.degrees(d.angle),
            d.L - (2 * d.C + d.teeth * PITCH),
        )
