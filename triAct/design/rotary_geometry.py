"""Nominal pitch radii in the Gemko nosepiece belt drawing (mm)."""

TURRET_PITCH_RADIUS_MM = 32.4
POD_PITCH_RADIUS_MM = 10.6
MOTOR_STEPS_PER_SPINDLE_TURN = 160 * 45 / 17
MOTOR_STEPS_PER_TURRET_TURN = (
    MOTOR_STEPS_PER_SPINDLE_TURN * TURRET_PITCH_RADIUS_MM / POD_PITCH_RADIUS_MM
)
TURRET_DETENT_STEPS = round(MOTOR_STEPS_PER_TURRET_TURN / 4)
TURRET_SEAT_HALF_DEG = 0.25


def dry_seat_positions():
    """Integer motor-equivalent knob positions within the nominal OR1 dry seat window."""
    seats = {}
    for magnification, target_angle in ((4, -90), (10, 0), (40, 90)):
        center = round(target_angle * MOTOR_STEPS_PER_TURRET_TURN / 360)
        for count in range(center - 1, center + 2):
            angle = count * 360 / MOTOR_STEPS_PER_TURRET_TURN
            if abs(angle - target_angle) <= TURRET_SEAT_HALF_DEG:
                seats[count] = magnification
    return seats
