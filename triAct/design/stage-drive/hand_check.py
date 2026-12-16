"""Repeat the established hand probes; refine the X clutch approach from the right."""

from pathlib import Path
import sys
import math
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "remote-linkage"))
import hand_access as hand  # noqa: E402

original = hand.directions
evaluate = hand.wheel_and_clutch


def directions(out, first, second):
    yield from original(out, first, second)
    if np.array_equal(out, np.array([1.0, 0, 0])):
        for inclination in (75, 70, 65, 80, 60, 85, 55, 50):
            tilt = math.radians(inclination)
            for azimuth in range(275, 356, 5):
                angle = math.radians(azimuth)
                yield math.cos(tilt) * out + math.sin(tilt) * (
                    math.cos(angle) * first + math.sin(angle) * second
                )


def assess(parts, name, mat, field):
    hand.directions = directions if name == "Stage X" else original
    return evaluate(parts, name, mat, field)


hand.wheel_and_clutch = assess
hand.main()
