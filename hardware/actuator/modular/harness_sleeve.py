"""Neutral axisymmetric sleeve section, measured along the free cable from the clamp exit."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Sleeve:
    length_mm: float
    middle_fraction: float
    middle_wall_mm: float
    tip_wall_mm: float

    @property
    def section(self):
        return (
            (0.0, 3.0),
            (self.length_mm * self.middle_fraction, self.middle_wall_mm),
            (self.length_mm, self.tip_wall_mm),
        )

    def wall(self, stations):
        position, thickness = zip(*self.section)
        return np.where(
            stations < self.length_mm, np.interp(stations, position, thickness), 0.0
        )


ORIGINAL = Sleeve(120.0, 0.5, 2.0, 1.0)

LONG = Sleeve(240.0, 0.4, 0.7, 0.5)
LONG_LEADS = ("J4-motor", "J5-motor", "J5-feedback", "J6-feedback")


def installed_sleeve(config, label):
    spec = config.get("sleeves")
    if spec and label in spec["long_leads"]:
        return Sleeve(**spec["long_section"])
    return ORIGINAL
