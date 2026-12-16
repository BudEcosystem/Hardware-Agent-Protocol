"""Analytic cartridge solids. Dimensions in millimetres in the common pod frame."""

import math
import cadquery as cq
from cadquery import Vector as V


def cyl(r, z0, z1, x=0, y=0):
    return cq.Solid.makeCylinder(r, z1 - z0, V(x, y, z0))


def box(x0, x1, y0, y1, z0, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def ring(a, b, lo, hi):
    return cyl(b, lo, hi).cut(cyl(a, lo - 0.01, hi + 0.01))


def lathe(points):
    return (
        cq.Workplane("XZ").polyline(points).close().revolve(360, (0, 0), (0, 1)).val()
    )


def polygon(points, low, high):
    return (
        cq.Workplane("XY")
        .workplane(offset=low)
        .polyline(points)
        .close()
        .extrude(high - low)
        .val()
    )


def hexagon(r, lo, hi):
    return polygon(
        [
            (r * math.cos(i * math.pi / 3), r * math.sin(i * math.pi / 3))
            for i in range(6)
        ],
        lo,
        hi,
    )


def dform(r, flat, lo, hi):
    return cyl(r, lo, hi).cut(box(flat, r + 1, -r - 1, r + 1, lo - 0.1, hi + 0.1))


def ypin(radius, length, z):
    return cq.Solid.makeCylinder(radius, length, V(0, -length / 2, z), V(0, 1, 0))


def arc(a, b, lo, hi, z0, z1):
    def v(r, t):
        return V(r * math.cos(math.radians(t)), r * math.sin(math.radians(t)), z0)

    point = (lo + hi) / 2
    edges = [
        cq.Edge.makeThreePointArc(v(b, lo), v(b, point), v(b, hi)),
        cq.Edge.makeLine(v(b, hi), v(a, hi)),
        cq.Edge.makeThreePointArc(v(a, hi), v(a, point), v(a, lo)),
        cq.Edge.makeLine(v(a, lo), v(b, lo)),
    ]
    return cq.Solid.extrudeLinear(cq.Wire.assembleEdges(edges), [], V(0, 0, z1 - z0))


def polar(r, deg):
    return r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))


POSTS = [(4.6044, -14.1707), (9.9700, -11.0729), (-4.0, 17.0)]
ANGLES = [math.degrees(math.atan2(y, x)) for x, y in POSTS]
CAP_SCREWS = [polar(7.32, t) for t in (0, 120, 240)]
parts = {}


def add(name, s, color, group, custom=False):
    s = s.clean()
    assert s.isValid() and len(s.Solids()) == 1, (name, len(s.Solids()))
    parts[name] = (s, color, group, custom)


def spindle():
    # A single blank has the keeper, drive flats, flange, journals and shank.
    s = lathe(
        [
            (0, 13.54),
            (7.37, 13.54),
            (7.57, 13.80),
            (7.57, 14.52),
            (7.43, 14.66),
            (5.43, 14.66),
            (5.43, 16.27),
            (0, 16.27),
        ]
    )
    s = s.fuse(
        hexagon(8.75, 16.25, 18.59),
        cyl(11.65, 18.31, 19.20),
        cyl(3.55, 19.19, 19.75),
        cyl(3.000, 19.74, 23.75),
        cyl(2.9965, 23.74, 36.85),
        dform(2.199, 1.700, 36.84, 49.60),
    )
    s = s.cut(box(2.320, 4, -4, 4, 28.87, 36.855))
    s = s.cut(ypin(0.4985, 12, 25.29), ypin(0.4985, 12, 29.52))
    # ISO tapped holes in STEP use the major envelope, annotated pilot/6H in the drawing.
    s = s.cut(cyl(1.000, 43.45, 50.1), cq.Solid.makeCone(0, 0.8, 0.48, V(0, 0, 42.97)))
    return s


def collar():
    s = lathe(
        [
            (0, 30.26),
            (5.60, 30.26),
            (5.60, 30.77),
            (4.78, 30.77),
            (4.78, 31.16),
            (3.90, 31.16),
            (3.90, 33.00),
            (4.78, 33.00),
            (4.78, 34.06),
            (0, 34.06),
        ]
    )
    for i in range(3):
        s = s.fuse(arc(4.61, 5.55, 120 * i + 63.5, 120 * i + 116.5, 28.95, 30.30))
    return s.cut(dform(3.024, 2.352, 28, 35))


def fork():
    s = arc(4.13, 7.45, -68, 68, 31.39, 32.79).fuse(
        box(6.8, 24.8, -1.17, 1.17, 31.56, 32.76),
        box(24.1, 26.56, -0.88, 0.88, 31.52, 33.32),
    )
    h = cq.Solid.makeCylinder(0.600, 3.23, V(26.60, 0, 32.42), V(-1, 0, 0))
    return s.cut(h)


def encoder():
    s = lathe(
        [
            (0, 36.85),
            (2.85, 36.85),
            (2.85, 37.85),
            (7.30, 37.85),
            (7.30, 38.50),
            (2.85, 38.5),
            (2.85, 42.45),
            (3.55, 42.45),
            (3.55, 42.93),
            (3.000, 42.93),
            (3, 46.76),
            (0, 46.76),
        ]
    )
    return s.cut(dform(2.216, 1.725, 36, 47))


def wheel():
    s = lathe(
        [
            (0, 46.93),
            (3.55, 46.93),
            (3.55, 48.16),
            (7.4, 48.16),
            (7.4, 48.2),
            (17.7, 48.2),
            (18.9, 47.95),
            (19.52, 48.2),
            (19.78, 48.72),
            (19.78, 49.20),
            (20.03, 49.85),
            (20.03, 52.05),
            (19.82, 52.58),
            (19, 53),
            (18.55, 53.29),
            (17.8, 53.32),
            (17.08, 53.18),
            (16.56, 52.94),
            (15.30, 52.65),
            (14.0, 52.57),
            (0, 52.57),
        ]
    )
    # 72 open flutes allow end-mill manufacture or a knurled outer finish.
    flutes = [cyl(0.56, 49.0, 52.64, *polar(20.33, i * 5)) for i in range(72)]
    return s.cut(*flutes).cut(dform(2.220, 1.735, 44.9, 49.90), cyl(3.40, 49.90, 54))


def bridge(upper):
    z = 43.05 if upper else 21.35
    h = 2.10 if upper else 1.6
    low = 42.48 if upper else 19.35
    shoulder = 42.70 if upper else 19.75
    face = 47.16 if upper else 23.76
    s = cyl(8.70, low, face)
    if not upper:
        s = s.fuse(cyl(8.997, 19.56, 21.35))
    for angle, (x, y) in zip(ANGLES, POSTS):
        beam = box(0, math.hypot(x, y), -2.17, 2.17, z, z + h).rotate(
            (0, 0, 0), (0, 0, 1), angle
        )
        s = s.fuse(beam, cyl(2.17, z, z + h, x, y))
    s = s.cut(
        cyl(5.5, low - 0.1, shoulder + 0.01),
        cyl(6.003 if not upper else 6.013, shoulder, face + 0.01),
    )
    for i, (x, y) in enumerate(POSTS):
        s = s.cut(cyl(0.80 if upper else 1.08, z - 0.1, z + h + 0.1, x, y))
        if i < 2:
            a, b = (z - 0.02, z + 0.81) if upper else (z + h - 0.81, z + h + 0.02)
            pilot = cyl(1.305, a, b, x, y)
            if i == 1:
                dx, dy = POSTS[1][0] - POSTS[0][0], POSTS[1][1] - POSTS[0][1]
                angle = math.degrees(math.atan2(dy, dx))
                pilot = (
                    cq.Workplane("XY")
                    .workplane(offset=a)
                    .center(x, y)
                    .slot2D(2.89, 2.610, angle)
                    .extrude(b - a)
                    .val()
                )
            s = s.cut(pilot)
    for x, y in CAP_SCREWS:
        s = s.cut(cyl(0.7, face - 2.55, face + 0.1, x, y))
    return s


def cap(z):
    s = ring(5.5, 8.68, z, z + 0.70)
    for x, y in CAP_SCREWS:
        s = s.cut(cyl(0.78, z - 0.1, z + 0.9, x, y))
        if z > 40:
            s = s.cut(cq.Solid.makeCone(0.76, 1.47, 0.71, V(x, y, z - 0.01)))
    return s


def through_screw(d, rl, tip, bearing, head, kind="socket", af=1.5):
    r = d / 2
    if kind == "flush":
        s = cyl(r, tip, bearing - rl + 0.02).fuse(
            cq.Solid.makeCone(r, head, rl, V(0, 0, bearing - rl))
        )
        return s.cut(hexagon(af / math.sqrt(3), bearing - 0.62, bearing + 0.1))
    s = cyl(r, tip, bearing + 0.01).fuse(cyl(head, bearing, bearing + rl))
    if kind == "slot":
        return s.cut(
            box(
                -head - 0.1,
                head + 0.1,
                -0.17,
                0.17,
                bearing + rl - 0.30,
                bearing + rl + 0.1,
            )
        )
    return s.cut(hexagon(af / math.sqrt(3), bearing + rl - 0.90, bearing + rl + 0.1))


def bearing(prefix, z):
    # Shield/ring geometry is a fit envelope using EZO abutments, not races/balls for FEA.
    add(prefix + " inner ring", ring(3.000, 3.68, z, z + 4), "steel", "shaft")
    add(
        prefix + " outer ring",
        ring(5.35, 6.000, z, z + 4),
        "steel",
        "fixed" if prefix == "locating" else "float",
    )
    for j, h in enumerate([z + 0.15, z + 3.71]):
        add(
            prefix + " shield " + str(j + 1),
            ring(3.77, 5.36, h, h + 0.14),
            "shield",
            "fixed" if prefix == "locating" else "float",
        )


def build():
    add("01 Integral output spindle", spindle(), "steel", "shaft", True)
    add("02 Sliding D dog collar", collar(), "bronze", "collar", True)
    add("03 Tapped selector fork", fork(), "steel", "fork", True)
    add("04 Keyed encoder and upper journal", encoder(), "steel", "shaft", True)
    add("05 D-bore handwheel", wheel(), "black", "shaft", True)
    add("06 Lower bearing bridge", bridge(False), "al", "fixed", True)
    add("07 Floating upper bearing bridge", bridge(True), "al", "fixed", True)
    add("08 Lower keeper plate", cap(23.76), "al", "fixed", True)
    add("09 Upper keeper plate", cap(47.16), "al", "fixed", True)
    add(
        "10 Ground inner spacer",
        ring(3.035, 3.55, 23.75, 24.78),
        "steel",
        "shaft",
        True,
    )
    for tag, z in [("lower", 25.79), ("upper", 28.82)]:
        add(
            tag + " idler thrust washer",
            ring(3.04, 4.25, z, z + 0.20),
            "steel",
            "shaft",
        )
    for tag, z in [("lower", 25.29), ("upper", 29.52)]:
        add(tag + " transverse pin", ypin(0.5, 8, z), "steel", "shaft")
    bearing("locating", 19.75)
    bearing("floating", 42.93)
    for i, (x, y) in enumerate(POSTS, 1):
        s = cyl(1.75, 22.95, 39.84).fuse(
            cyl(0.883, 39.84, 41.15), cyl(0.7, 41.15, 46.80)
        )
        if i < 3:
            s = s.fuse(cyl(1.298, 22.22, 22.96))
        s = s.cut(cyl(1.0, 22.0, 28.1))
        add(
            "Ground tower " + str(i),
            s.translate((x, y, 0)),
            "steel",
            "fixed",
            i in (1, 3),
        )
        sleeve = hexagon(1.54, 40.64, 43.05)
        if i < 3:
            sleeve = sleeve.fuse(cyl(1.298, 43.04, 43.78))
        sleeve = sleeve.cut(cyl(0.895, 40.5, 41.15), cyl(0.76, 41.15, 44.0))
        add(
            "PCB clamp spacer " + str(i),
            sleeve.translate((x, y, 0)),
            "al",
            "fixed",
            i in (1, 3),
        )
        fix = (
            through_screw(2.0, 0.95, 0.0, 8.0, 1.95, "flush")
            .rotate((0, 0, 0), (1, 0, 0), 180)
            .translate((x, y, 27.55))
        )
        add("Deck M2x8 countersunk " + str(i), fix, "steel", "fixed")
        nut = hexagon(3.0 / math.sqrt(3), 45.15, 46.35).cut(cyl(0.70, 45, 47))
        add(
            "Upper bridge M1.4 nut " + str(i),
            nut.translate((x, y, 0)),
            "steel",
            "fixed",
        )
    for j, z in [("lower", 24.46), ("upper", 47.86)]:
        for i, (x, y) in enumerate(CAP_SCREWS, 1):
            fast = (
                through_screw(1.4, 0.70, z - 3, z, 1.40, "flush", 0.9)
                if j == "upper"
                else through_screw(1.4, 0.9, z - 3, z, 1.25, "slot")
            )
            add(
                j + " plate M1.4x3 " + str(i),
                fast.translate((x, y, 0)),
                "steel",
                "fixed",
            )
    add("Wheel load washer", ring(1.10, 3.20, 49.90, 50.40), "steel", "shaft")
    add(
        "Wheel M2x6 socket screw",
        through_screw(2.0, 2.0, 44.40, 50.40, 1.90),
        "steel",
        "shaft",
    )
    return parts
