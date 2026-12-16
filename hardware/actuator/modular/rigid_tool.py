"""Flange-frame mass properties and collision envelopes for a rigid end tool."""

from dataclasses import dataclass
import math

import numpy as np


def vector(value, length):
    if (
        not isinstance(value, (tuple, list))
        or len(value) != length
        or any(type(n) not in (float, int) or not math.isfinite(n) for n in value)
    ):
        raise ValueError(f"expected {length} finite tool coordinates")
    return tuple(float(n) for n in value)


@dataclass(frozen=True)
class RigidTool:
    """Coordinates are mm. Tensor entries are about the COM, in flange axes."""

    center_mm: tuple
    inertia_kgm2: tuple
    work_point_mm: tuple
    mount_bounds_mm: tuple
    body_bounds_mm: tuple
    clock_quarters: int = 0

    def __post_init__(self):
        if type(self.clock_quarters) is not int or self.clock_quarters not in range(4):
            raise ValueError("tool clock must be 0, 1, 2 or 3 quarter turns")
        for name in ("center_mm", "work_point_mm", "inertia_kgm2", "mount_bounds_mm"):
            object.__setattr__(
                self,
                name,
                vector(
                    getattr(self, name),
                    3 if name in ("center_mm", "work_point_mm") else 6,
                ),
            )
        if not isinstance(self.body_bounds_mm, (tuple, list)):
            raise ValueError("tool body envelopes must be a list of boxes")
        object.__setattr__(
            self, "body_bounds_mm", tuple(vector(b, 6) for b in self.body_bounds_mm)
        )
        for bounds in self.boxes:
            if any(lo >= hi for lo, hi in zip(bounds[:3], bounds[3:])):
                raise ValueError("tool envelope dimensions must be positive")
        if self.mount_bounds_mm[2] != 0:
            raise ValueError("the mating envelope must begin at flange z=0")
        lo, mid, hi = np.linalg.eigvalsh(self.tensor)
        if lo <= 0 or hi > lo + mid + 1e-12 * hi:
            raise ValueError("tool COM inertia must have physical principal moments")
        cloud = np.asarray(self.boxes)
        if np.any(self.center_mm < cloud[:, :3].min(axis=0)) or np.any(
            self.center_mm > cloud[:, 3:].max(axis=0)
        ):
            raise ValueError("tool COM lies outside the bounding extents")

    @property
    def tensor(self):
        xx, yy, zz, xy, xz, yz = self.inertia_kgm2
        return np.array([[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]])

    @property
    def boxes(self):
        return (self.mount_bounds_mm, *self.body_bounds_mm)

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or set(data) - {"clock_quarters"} != set(
            cls.__dataclass_fields__
        ) - {"clock_quarters"}:
            raise ValueError("invalid rigid tool fields")
        return cls(**data)
