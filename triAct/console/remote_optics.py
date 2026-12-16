"""Synthetic Gemko calibration for the mounted AX07 and AX08 linkages."""

import math

from triAct.design import beam_geometry as beam, iris_geometry as iris
from triAct.design.rotary_geometry import MOTOR_STEPS_PER_SPINDLE_TURN

STEP_DEG = 360 / MOTOR_STEPS_PER_SPINDLE_TURN
# Independent optical switching distance in the fixture. A real head needs
# its own measured port transmission versus the physical pushrod position.
SEAT_MM = 0.10
OCULAR_MM = beam.selector_travel_mm(beam.MIN_ANGLE_DEG)
CAMERA_MM = beam.selector_travel_mm(beam.MAX_ANGLE_DEG)
IRIS_CLOSED_DEG = iris.lever_angle_deg(iris.MIN_ANGLE_DEG)
IRIS_OPEN_DEG = iris.lever_angle_deg(iris.MAX_ANGLE_DEG)


def iris_mark(lever_deg):
    """Assumed fixture aperture scale between the two physical lever poses."""
    return 20 + 80 * (lever_deg - IRIS_CLOSED_DEG) / (IRIS_OPEN_DEG - IRIS_CLOSED_DEG)


def iris_input(mark):
    low, high = iris.MIN_ANGLE_DEG, iris.MAX_ANGLE_DEG
    for _ in range(40):
        mid = (low + high) / 2
        if iris_mark(iris.lever_angle_deg(mid)) < mark:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def port_at(pushrod_mm):
    if abs(pushrod_mm - OCULAR_MM) <= SEAT_MM:
        return "ocular"
    if abs(pushrod_mm - CAMERA_MM) <= SEAT_MM:
        return "camera"
    return None


class LinkageSettings:
    def __init__(self, initial_iris):
        self.origin = {
            "iris_pct": iris_input(initial_iris),
            "beam_path": beam.MIN_ANGLE_DEG,
        }
        self.windows = {
            "iris_pct": (
                math.ceil((iris.MIN_ANGLE_DEG - self.origin["iris_pct"]) / STEP_DEG),
                math.floor((iris.MAX_ANGLE_DEG - self.origin["iris_pct"]) / STEP_DEG),
            ),
            "beam_path": (
                0,
                math.floor((beam.MAX_ANGLE_DEG - beam.MIN_ANGLE_DEG) / STEP_DEG),
            ),
        }
        # Each table uses achievable integer motor coordinates within both CAD stops.
        self.iris_marks = {
            i: iris_mark(iris.lever_angle_deg(self.angle("iris_pct", i)))
            for i in range(self.windows["iris_pct"][0], self.windows["iris_pct"][1] + 1)
        }
        self.beam_marks = {"ocular": 0, "camera": self.windows["beam_path"][1]}
        for label, count in self.beam_marks.items():
            if (
                port_at(beam.selector_travel_mm(self.angle("beam_path", count)))
                != label
            ):
                raise ValueError(
                    "The fixture cannot reach both selector detents within the shaft stops."
                )

    def angle(self, control, count):
        return self.origin[control] + count * STEP_DEG

    def target(self, control, value):
        if control == "beam_path":
            return self.beam_marks[value], value
        count = min(self.iris_marks, key=lambda i: abs(self.iris_marks[i] - value))
        return count, self.iris_marks[count]

    def registration(self):
        return {
            "iris_percent_at_each_step": self.iris_marks,
            "beam_marks": self.beam_marks,
            "selector_detents_mm": [OCULAR_MM, CAMERA_MM],
            "selector_acceptance_mm": SEAT_MM,
            "crank_zero_degrees": self.origin,
            "step_degrees": STEP_DEG,
        }


class RemoteLinkages:
    """Distal optical plant driven exclusively by physically applied knob pulses."""

    def __init__(self, settings):
        self.settings = settings
        self.output = {
            "beam_path": OCULAR_MM,
            "iris_pct": iris.lever_angle_deg(settings.origin["iris_pct"]),
        }
        self.detached = set()

    def apply(self, control, count):
        a = self.settings.angle(control, count)
        if control == "iris_pct":
            drive = iris.wire_travel_mm(a)
            demanded = iris.lever_angle_deg(a)
        else:
            drive = beam.selector_travel_mm(a)
            demanded = drive
        if control not in self.detached:
            self.output[control] = demanded
        output = self.output[control]
        if control == "iris_pct":
            return iris_mark(output), dict(
                crank_deg=a, wire_from_neutral_mm=drive, iris_lever_deg=output
            )
        return port_at(output), dict(
            crank_deg=a, demanded_travel_mm=drive, selector_travel_mm=output
        )
