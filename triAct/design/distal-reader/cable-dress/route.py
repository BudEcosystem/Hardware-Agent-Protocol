"""Dimensioned cable design in the frozen workstation's world millimetres."""

from pathlib import Path
import sys
import math
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent))
from geometry import world, uvw  # noqa: E402

OD = 2.84
USB_RADIUS = 1.42
LED_RADIUS = 0.45
SLEEVE_R = 4.2
SLEEVE_IN = 3.74
COMB_X = 136.0
Z = 5.65
CROSSING_Z = 41.0
CROSSING_START = (-56.0, 109.0)
CROSSING_END = (94.0, 181.64)
SADDLE_X = (-56.0, 80.0)
LAMP_SADDLE_Y = 78.0
SADDLE_BASE_Z = (38.5, -0.18)


def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def line(a, b, spacing=1.4):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return np.linspace(a, b, max(2, math.ceil(np.linalg.norm(b - a) / spacing) + 1))


def chain(*segs):
    return np.concatenate([segs[0], *[s[1:] for s in segs[1:]]])


def length(v):
    return float(np.linalg.norm(np.diff(v, axis=0), axis=1).sum())


def formed(knots, radius):
    pts = np.asarray(knots, float)
    rs = np.broadcast_to(radius, (len(pts) - 2,))
    out = []
    prev = pts[0]
    stats = []
    for j in range(1, len(pts) - 1):
        c = pts[j]
        u = unit(c - pts[j - 1])
        v = unit(pts[j + 1] - c)
        phi = math.acos(float(np.clip(u @ v, -1, 1)))
        if phi < 0.00001:
            continue
        r = rs[j - 1]
        trim = r * math.tan(phi / 2)
        a = c - trim * u
        b = c + trim * v
        if (a - prev) @ u < -0.02:
            raise ValueError(("overlapping bends", j, (a - prev) @ u, pts.tolist()))
        n = unit(np.cross(u, v))
        side = np.cross(n, u)
        o = a + r * side
        arc = np.array(
            [
                o - r * side * math.cos(t) + r * u * math.sin(t)
                for t in np.linspace(0, phi, max(3, math.ceil(phi * r / 1.3) + 1))
            ]
        )
        out.extend((line(prev, a), arc))
        prev = b
        stats.append(float(r))
    if (pts[-1] - prev) @ (pts[-1] - pts[-2]) < -0.001:
        raise ValueError(("overlapping final bend", prev, pts[-1]))
    out.append(line(prev, pts[-1]))
    return chain(*out)


def common(offset_y, offset_z):
    radius = 32.0 - offset_y
    a = np.array((COMB_X, 180.0 + offset_y, Z + offset_z))
    b = np.array((285.0, 180.0 + offset_y, Z + offset_z))
    arc = np.array(
        [
            [285 + radius * math.sin(t), 212 - radius * math.cos(t), Z + offset_z]
            for t in np.linspace(0, math.pi, 92)
        ]
    )
    c = np.array([195.0, 212.0 + radius, Z + offset_z])
    return chain(line(a, b), arc, line(arc[-1], c))


def frame(path):
    t = np.gradient(path, axis=0)
    norm = np.linalg.norm(t, axis=1)
    for j in np.flatnonzero(norm < 1e-8):
        t[j] = t[max(0, j - 1)]
    t = t / np.linalg.norm(t, axis=1)[:, None]
    # Pitch is always well under vertical except at the camera mouth. Transport an
    # exact terminal +Y,+Z frame backwards through the station branch.
    v = np.array((0.0, 1.0, 0.0))
    vs = []
    for b in t[::-1]:
        v = unit(v - b * (v @ b))
        vs.append(v.copy())
    vs = np.array(vs[::-1])
    return t, vs, np.cross(t, vs)


def branch(st):
    e, u, v, n = uvw(st)
    start = world(st, -37, 0, -3.9)
    dy = 1.64 if st == "iris" else -1.64
    d = -0.62
    if st == "iris":
        knots = [
            start,
            start - 26 * u,
            (-55, -85, 46),
            (-56, -62, 41),
            (-56, 73, 41),
            (*CROSSING_START, CROSSING_Z),
            (*CROSSING_END, CROSSING_Z),
            (125, 180 + dy, 5.03),
            (COMB_X, 180 + dy, Z + d),
        ]
    else:
        knots = [
            start,
            start - 23 * u,
            (80, -91, 193),
            (102, -83, 196),
            (115, -61, 219),
            (118, -42, 218),
            (113, 13, 200),
            (84, 81, 140),
            (115, 107, 115),
            (125, 119, 78),
            (108, 142, 36),
            (90, 155, 12),
            (105, 180 + dy, Z + d),
            (COMB_X, 180 + dy, Z + d),
        ]
    return formed(knots, 18.5)


def sidepair(st, usb):
    iy = 1 if st == "iris" else -1
    t, v, w = frame(usb)
    routes = {}
    # Wires follow USB after the first 42 mm. Keep the incoming tag/LED pigtail on
    # the rear of the camera board, away from the optical field and lens.
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(usb, axis=0), axis=1))]
    j = np.searchsorted(s, 87.0 if st == "iris" else 76.0)
    centre = usb + (iy * (1.20 - 1.64)) * v + 2.15 * w
    root = world(st, 8, 7, -9.13)
    if st == "iris":
        bends = [
            world(st, 8, 7, -19),
            (29, -108, 51.5),
            (8, -108, 52.0),
            (-25, -104, 53.5),
            (-39, -101, 50),
            (-50, -94, 48.5),
            (-49, -79, 48.2),
        ]
    else:
        bends = [
            world(st, 8, 7, -19),
            (80, -107, 264),
            (80, -107, 237),
            (78, -102, 211),
            (83, -98, 201),
        ]
    front = formed([root, *bends, centre[j] - t[j] * 10, centre[j]], 4.5)
    tt = np.gradient(front, axis=0)
    tt /= np.linalg.norm(tt, axis=1)[:, None]
    e, U, V, N = uvw(st)
    initial = -U
    side = []
    s0 = initial.copy()
    for T in tt:
        s0 = unit(s0 - T * np.dot(T, s0))
        side.append(s0)
    side = np.array(side)
    last = unit(iy * v[j] - tt[-1] * np.dot(tt[-1], iy * v[j]))
    roll = math.atan2(np.dot(np.cross(side[-1], last), tt[-1]), side[-1] @ last)
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(front, axis=0), axis=1))]
    phase = np.clip(dist / dist[-1], 0, 1)
    phase = phase * phase * (3 - 2 * phase)
    V0 = np.cos(roll * phase)[:, None] * side + np.sin(roll * phase)[
        :, None
    ] * np.cross(tt, side)
    for pol, sign in [("positive", 1), ("return", -1)]:
        near = centre + sign * 0.58 * iy * v
        local = front + sign * (1.27 + (0.58 - 1.27) * phase)[:, None] * V0
        local[-1] = near[j]
        routes[pol] = (chain(local, near[j:]), iy * (1.78 if sign == 1 else 0.62))
    return routes


def network():
    result = {}
    out = {}
    for st in ("iris", "beam"):
        iy = 1 if st == "iris" else -1
        usb = branch(st)
        wrapped = common(iy * 1.64, -0.62)
        partial = chain(usb, wrapped)
        # The supplied cord continues as its own labelled plug; entire jacket from
        # the moulded camera-end termination to the back of the USB plug is 1 m.
        # Roll the last section out in free desk space rather than hiding excess.
        tail = formed(
            [
                partial[-1],
                partial[-1] + [-30, 0, 0],
                partial[-1] + [-65, -iy * 12, 0],
                partial[-1] + [-95, -iy * 17, 0],
            ],
            19,
        )
        before = chain(partial, tail)
        remaining = 1000.0 - length(before)
        if remaining < 0:
            raise ValueError((st, "too long", remaining))
        end = before[-1] + remaining * unit(before[-1] - before[-2])
        lead = chain(before, line(before[-1], end))
        result[st + " USB"] = lead
        out[st] = dict(
            usb=lead, branch=usb, terminal=end, terminal_axis=unit(lead[-1] - lead[-2])
        )
        for pol, (local, dy) in sidepair(st, usb).items():
            cm = common(dy, 1.53)
            # Splitter is at rear, centered between two USB strain reliefs; the
            # feed has two identical independent resistor-protected LED returns.
            term = np.array(
                (121.0, 243.5 - iy * (2.4 if pol == "positive" else 0.80), 8.5)
            )
            tail = formed([cm[-1], cm[-1] + [-12, 0, 0], term + [5, 0, 0], term], 3.2)
            result[st + " " + pol] = chain(local, cm, tail)
    return result, out


if __name__ == "__main__":
    r, o = network()
    for k, p in r.items():
        print(k, length(p), p[-1].round(2))
