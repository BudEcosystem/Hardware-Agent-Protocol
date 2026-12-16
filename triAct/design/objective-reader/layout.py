"""Optical dimensions in turret-local millimetres. Azimuth zero points at the slide."""

import math

BEAMS = (-15.0, -7.5, 7.5, 15.0)  # 4x, 10x, 40x, registration
IDS = ("10x", "40x", "100x", "4x")
RAD = 38.6
PLANE = -18.0
SEATED = 39.6
CREST = 41.25
FREE = 38.15
SLOT_WIDTH = 1.02
SLOT_DEPTH = 1.95
DOG_WINDOW = 0.52
PHASE = {n: 90 * i for i, n in enumerate(IDS)}
OPEN = {"4x": 0, "10x": 1, "40x": 2}


def xy(deg, r):
    a = math.radians(deg)
    return (r * math.sin(a), -r * math.cos(a))


def offset(deg, tangent, radius):
    a = math.radians(deg)
    return (
        radius * math.sin(a) + tangent * math.cos(a),
        -radius * math.cos(a) + tangent * math.sin(a),
    )


def cam(a):
    a = abs(a)
    # Four degrees of approach at each end lift the spring probe from its stop.
    if a > 38:
        return 38.05 - (a - 38) * (38.05 - 35.8) / 2
    if a > 22:
        return 38.05
    if a > 19:
        return CREST - (a - 19) * (CREST - 38.05) / 3
    return SEATED + (CREST - SEATED) * min(1, max(0, (a - 0.10) / 2.8))


def outline():
    a = [i * 0.1 for i in range(-400, 401)]
    return [xy(t, cam(t)) for t in a] + [xy(t, 35.8) for t in reversed(a[1:-1])]


def aperture(deg):
    return [
        offset(deg, t, RAD + r)
        for t, r in (
            (-SLOT_WIDTH / 2, -SLOT_DEPTH / 2),
            (SLOT_WIDTH / 2, -SLOT_DEPTH / 2),
            (SLOT_WIDTH / 2, SLOT_DEPTH / 2),
            (-SLOT_WIDTH / 2, SLOT_DEPTH / 2),
        )
    ]
