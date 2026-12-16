"""Support of a circular stage cam with two machined flats, in spindle coordinates (mm)."""

from math import cos, hypot, radians, sin, sqrt

OPEN = 96.0
RADIUS = 3.125
CLOSED_HEIGHT = 2.30
OPEN_HEIGHT = 3.57


def normal(angle):
    angle = radians(angle)
    return (-sin(angle), -cos(angle))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


CENTER = tuple(0.57 * q for q in normal(OPEN))


def flat_ends(angle, height):
    n = normal(angle)
    t = (-n[1], n[0])
    half = sqrt(RADIUS**2 - (height - dot(CENTER, n)) ** 2)
    return [
        tuple(height * x + (dot(CENTER, t) + sign * half) * y for x, y in zip(n, t))
        for sign in (-1, 1)
    ]


def support(angle, closed=CLOSED_HEIGHT, opened=OPEN_HEIGHT):
    """Exact flat-follower displacement from the shaft to its tangent, ignoring friction."""
    n = normal(angle)
    flats = [(0, closed), (OPEN, opened)]
    circle_contact = tuple(c + RADIUS * v for c, v in zip(CENTER, n))
    candidates = [circle_contact] + [p for a, h in flats for p in flat_ends(a, h)]
    return max(
        dot(p, n)
        for p in candidates
        if all(dot(p, normal(a)) <= h + 1e-10 for a, h in flats)
    )


def margins():
    angles = [i / 20 for i in range(-400, 2321)]
    rows = []
    for dc in (-0.02, 0, 0.02):
        for do in (-0.02, 0, 0.02):
            heights = [support(a, CLOSED_HEIGHT + dc, OPEN_HEIGHT + do) for a in angles]
            limits = []
            for pos in (0, OPEN):
                for sign in (-1, 1):
                    # Start 1 degree toward departure, allowing angular installation error.
                    start = support(pos + sign, CLOSED_HEIGHT + dc, OPEN_HEIGHT + do)
                    window = [
                        v
                        for a, v in zip(angles, heights)
                        if 1 <= sign * (a - pos) <= 20
                    ]
                    limits.append(max(window) - start)
            rows.append(
                dict(
                    flat_errors_mm=[dc, do],
                    barrier_mm=limits,
                    max_opening_from_nominal_closed_mm=max(heights) - CLOSED_HEIGHT,
                )
            )
    assert all(min(row["barrier_mm"]) > 0.06 for row in rows)
    return dict(
        end_angles_deg=[0, OPEN],
        working_stroke_mm=support(OPEN) - support(0),
        largest_candidate_swept_radius_mm=RADIUS + hypot(*CENTER),
        smallest_height_barrier_per_newton_mJ=min(min(r["barrier_mm"]) for r in rows),
        highest_shoe_travel_mm=max(
            r["max_opening_from_nominal_closed_mm"] for r in rows
        ),
        cases=rows,
    )
