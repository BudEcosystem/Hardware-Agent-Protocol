"""Bounded reference-state model for a positively identified geometric focus fixture.

The observer returns independently acquired home, interlock and permit evidence.
The model callback uses signed physical slide travel. Real installations need a
qualified bound on actual stage displacement per limited command before using it.
"""

from dataclasses import dataclass

START_LOW = -3.90
START_HIGH = -1.80
RELATIVE_LIMIT = 1.60
ABSOLUTE_LIMIT = 4.50


class Inhibit(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    shadow: float
    upper_ok: bool = True
    lower_ok: bool = True
    armed: bool = True
    fresh: bool = True
    direction_ok: bool = True


def search(observe, jog, park_witness, *, cancel=lambda: False):
    if not park_witness:
        raise Inhibit("Park witness missing")
    displacement = travel = 0.0
    steps = 0

    def sample():
        if cancel():
            raise Inhibit("Cancelled")
        r = observe()
        if not (r.fresh and r.direction_ok and r.armed and r.upper_ok and r.lower_ok):
            raise Inhibit("Permit, hard limit, freshness or direction evidence lost")
        if not 0.0 <= r.shadow <= 1.0:
            raise Inhibit("Home channel invalid")
        return r.shadow

    def approach(test, step):
        nonlocal displacement, travel, steps
        while not test(sample()):
            new = round(displacement + step, 6)
            if abs(new) > RELATIVE_LIMIT + 1e-9 or travel + abs(step) > ABSOLUTE_LIMIT + 1e-9:
                raise Inhibit("Bounded search expired")
            jog(step)
            displacement = new
            travel += abs(step)
            steps += 1

    # Bright -> dark -> bright must be seen before the repeatable all-down final edge.
    approach(lambda v: v <= 0.10, 0.05)
    approach(lambda v: v >= 0.90, -0.05)
    approach(lambda v: v <= 0.10, 0.05)
    approach(lambda v: v >= 0.50, -0.01)
    sample()
    return dict(relative_mm=displacement, total_mm=round(travel, 4), steps=steps)
