"""Kinematics and loss-of-power response of the SC1 cam in the six-slide fixture."""

from importlib import import_module
from math import atan2, degrees, hypot

# The same analytic, machined profile is consumed by the STEP and Blender exporters.
profile = import_module("triAct.design.rotor-reader.passive-handoff.stage.cam_profile")
OPEN_ANGLE = profile.OPEN
OPEN_TRAVEL = profile.OPEN_HEIGHT - profile.CLOSED_HEIGHT
# The corner of the OPEN flat furthest along the positive angular approach is the
# intervening maximum of spring compression on the 0..96° arc.
corner = profile.flat_ends(OPEN_ANGLE, profile.OPEN_HEIGHT)[0]
CREST_ANGLE = degrees(atan2(-corner[0], -corner[1]))
CREST_HEIGHT = hypot(*corner)
if not 0 < CREST_ANGLE < OPEN_ANGLE:
    corner = profile.flat_ends(OPEN_ANGLE, profile.OPEN_HEIGHT)[1]
    CREST_ANGLE = degrees(atan2(-corner[0], -corner[1]))
    CREST_HEIGHT = hypot(*corner)
assert 0 < CREST_ANGLE < OPEN_ANGLE


class StageClip:
    """Two rigid bodies: driven spindle and independently witnessed sprung shoe.

    Power-off settling is overdamped toward a local minimum. A directed disturbance
    has an explicit work budget against constant assumed preload. No gearbox inertia,
    coast time, glass strength or inferred spring/friction measurement is implied.
    """

    def __init__(self, *, preload_n=1.0):
        if not 0 < preload_n < float("inf"):
            raise ValueError("Use a finite positive follower preload")
        self.preload_n = preload_n
        self.angle = self.travel = 0.0
        self.jam_angle = None
        self.shoe_stuck = False
        self.cut_target = None
        self.disturbance_to_close_mj = 0.0

    def at(self, angle):
        expected = OPEN_TRAVEL if angle == OPEN_ANGLE else 0.0
        return abs(self.angle - angle) <= 0.001 and abs(self.travel - expected) <= 0.04

    @property
    def barrier_to_close_mj(self):
        height = profile.support(self.angle)
        return (
            self.preload_n * (CREST_HEIGHT - height)
            if self.angle > CREST_ANGLE
            else 0.0
        )

    def move(self, goal, deg):
        if self.angle == goal or (
            self.jam_angle is not None and self.angle == self.jam_angle
        ):
            return
        step = min(abs(goal - self.angle), deg)
        angle = self.angle + (step if goal > self.angle else -step)
        if self.jam_angle is not None:
            angle = (
                min(angle, self.jam_angle)
                if goal > self.angle
                else max(angle, self.jam_angle)
            )
        travel = profile.support(angle) - profile.CLOSED_HEIGHT
        if self.shoe_stuck:
            # A shoe hung away from the cam cannot follow it back. A cam trying
            # to push past that obstruction stalls at the last sampled angle.
            if travel > self.travel + 1e-8:
                return
        else:
            self.travel = travel
        self.angle = angle

    def drive(self, opening, dt):
        self.cut_target = None
        self.move(OPEN_ANGLE if opening else 0.0, 1440 * dt)

    def cut(self, dt):
        if self.cut_target is None:
            self.cut_target = (
                OPEN_ANGLE
                if self.angle > CREST_ANGLE
                and self.disturbance_to_close_mj < self.barrier_to_close_mj
                else 0.0
            )
            self.disturbance_to_close_mj = 0.0
        self.move(self.cut_target, 1440 * dt)
