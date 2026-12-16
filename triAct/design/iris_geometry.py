"""Nominal AX07 slider-crank geometry in installed millimetres and right-handed degrees."""

from math import cos, degrees, radians, sin, sqrt

MIN_ANGLE_DEG = -40.0
MAX_ANGLE_DEG = 40.0
REAR_AXIS_MM = (-54.0, 94.0, 150.0)
LEVER_AXIS_MM = (0.0, -32.0, 117.0)
REAR_CRANK_MM, REAR_LINK_MM = 10.0, 14.0
FRONT_LINK_MM = 12.0
FRONT_PIN_X_MM, FRONT_PIN_Y_MM = 29.0, -42.0


def rear_positions(angle_deg):
    """World (X,Z) crank and crosshead centres. Positive angle is about +Y."""
    if not MIN_ANGLE_DEG <= angle_deg <= MAX_ANGLE_DEG:
        raise ValueError(
            "AX07 requires a calibrated angle within the modeled ±40° stroke"
        )
    t = radians(angle_deg)
    x = REAR_AXIS_MM[0] + REAR_CRANK_MM * cos(t)
    z = REAR_AXIS_MM[2] - REAR_CRANK_MM * sin(t)
    sx = REAR_AXIS_MM[0] + REAR_CRANK_MM
    sz = z - sqrt(REAR_LINK_MM**2 - (sx - x) ** 2)
    return (x, z), (sx, sz)


def wire_travel_mm(angle_deg):
    """Core travel from neutral; positive travel feeds the core towards the lever."""
    _, (_, slider_z) = rear_positions(angle_deg)
    return REAR_AXIS_MM[2] - REAR_LINK_MM - slider_z


def front_positions(lever_deg):
    """World (X,Y) lever tip and constrained crosshead centres for a lever angle."""
    t = radians(lever_deg)
    x = FRONT_PIN_X_MM * cos(t) + 10 * sin(t)
    y = LEVER_AXIS_MM[1] + FRONT_PIN_X_MM * sin(t) - 10 * cos(t)
    return (x, y), (
        FRONT_PIN_X_MM,
        y + sqrt(FRONT_LINK_MM**2 - (x - FRONT_PIN_X_MM) ** 2),
    )


def lever_angle_deg(angle_deg):
    """Signed output about world +Z from the donor neutral; negative at positive input."""
    target = FRONT_PIN_Y_MM + FRONT_LINK_MM - wire_travel_mm(angle_deg)
    low, high = -30.0, 30.0
    for _ in range(54):
        mid = (low + high) / 2
        if front_positions(mid)[1][1] < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2
