"""Installation screen for one centered CFROBOT8.PLUS.045 camera lead in a coaxial TA90-A stack."""

from dataclasses import dataclass
import math

from kit import JOINT_MM, LINK_MM


@dataclass(frozen=True)
class AxialCameraCable:
    free_mm: float
    model = "igus CFROBOT8.PLUS.045"
    diameter_mm = 7.5
    twist_deg_per_m = 180.0
    zero_allowance_deg = 3.0
    end_exclusion_mm = 20.0
    speed_deg_s = 360.0
    accel_deg_s2 = 60.0

    @classmethod
    def for_layout(cls, layout):
        if any(kind == "elbow" for kind, _ in layout.modules):
            raise ValueError(
                "axial camera cable needs a straight bore through every module"
            )
        length = sum(
            JOINT_MM if kind == "joint" else LINK_MM for kind, _ in layout.modules
        )
        return cls(length - 2 * cls.end_exclusion_mm)

    @property
    def twist_budget_deg(self):
        return self.free_mm * self.twist_deg_per_m / 1000 - self.zero_allowance_deg

    def twists(self, values):
        return [sum(values)]

    @property
    def budgets(self):
        return [self.twist_budget_deg]

    def check_angles(self, angles_deg):
        # Assembly clocking is registered with the clamps open and both ends untwisted.
        # Only the algebraic rotation of the two end grips twists a freely suspended axial lead.
        if abs(sum(angles_deg)) > self.twist_budget_deg + 1e-8:
            raise ValueError("axial camera cable exceeds its installed twist allowance")

    def minimum_time(self, delta_rad):
        delta = max(abs(math.degrees(value)) for value in self.twists(delta_rad))
        # Cubic position profile has peak speed 1.5*d/T and peak acceleration 6*d/T².
        return max(
            1.5 * delta / self.speed_deg_s, math.sqrt(6 * delta / self.accel_deg_s2)
        )


@dataclass(frozen=True)
class GuidedCameraCable:
    """Each fixed bend isolates the torsion of the straight spans on its two sides."""

    lengths: tuple
    axes_by_span: tuple
    rating: int
    model = AxialCameraCable.model
    speed_deg_s = AxialCameraCable.speed_deg_s
    accel_deg_s2 = AxialCameraCable.accel_deg_s2
    minimum_time = AxialCameraCable.minimum_time

    @classmethod
    def for_layout(cls, layout):
        lengths, groups, axes = [], [], []
        axis = 0
        # First/last external grip inner edges lie 10 mm outside the mating planes.
        length = 10
        for part, _ in layout.modules:
            if part == "elbow":
                lengths.append(length + 20 - 8)
                groups.append(tuple(axes))
                length, axes = 20, []
            elif part == "joint":
                length += JOINT_MM
                axes.append(axis)
                axis += 1
            else:
                length += LINK_MM
        lengths.append(length + 10 - 8)
        groups.append(tuple(axes))
        return cls(tuple(lengths), tuple(groups), layout.guided_camera_deg_per_m)

    @property
    def budgets(self):
        return [
            length * self.rating / 1000 - AxialCameraCable.zero_allowance_deg
            for length in self.lengths
        ]

    def twists(self, values):
        return [sum(values[i] for i in group) for group in self.axes_by_span]

    def check_angles(self, angles_deg):
        for i, (angle, limit) in enumerate(
            zip(self.twists(angles_deg), self.budgets), 1
        ):
            if abs(angle) > limit + 1e-8:
                raise ValueError(
                    f"guided camera cable span {i} exceeds its installed twist allowance"
                )
