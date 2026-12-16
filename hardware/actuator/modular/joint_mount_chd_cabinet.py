"""Dimensioned cabinet-to-J1 cable paths in the CHD base frame, in mm."""

from dataclasses import dataclass
import csv
import json
import numpy as np
from joint_mount_chd_root_cable import DEST as ROOT, DEFAULT_RADIUS, JACKET_MM

DEST = ROOT / "cabinet"
LANES = (-15.0, -5.0, 5.0, 15.0)
FACE = -340.0
PANEL = 2.0
ENTRY_Z = 66.0
GRIP = 18.0
R = DEFAULT_RADIUS
ANGLE = np.deg2rad(30.0)
CABINET_ALLOWANCE = 500.0


@dataclass(frozen=True)
class PathEdge:
    start: np.ndarray
    tangent: np.ndarray
    normal: np.ndarray
    length: float
    radius: float = 0.0

    def at(self, fraction):
        s = np.asarray(fraction)[..., None] * self.length
        if self.radius == 0.0:
            return self.start + s * self.tangent
        a = s / self.radius
        return self.start + self.radius * (
            np.sin(a) * self.tangent + 2 * np.sin(a / 2) ** 2 * self.normal
        )

    def end_tangent(self):
        if self.radius == 0.0:
            return self.tangent
        a = self.length / self.radius
        return np.cos(a) * self.tangent + np.sin(a) * self.normal


def route(y, face=FACE, height=ENTRY_Z):
    start = np.array([-64.0, y, 57.0])
    tx = np.array([-1.0, 0.0, 0.0])
    up = np.array([0.0, 0.0, 1.0])
    first = PathEdge(start, -up, tx, R * (np.pi / 2 + ANGLE), R)
    rising = first.end_tangent()
    rise = (height - first.at(1)[2] - R * (1 - np.cos(ANGLE))) / np.sin(ANGLE)
    if rise < 0:
        raise ValueError("cabinet entry too low for the two specified bends")
    straight = PathEdge(first.at(1), rising, up, rise)
    level = PathEdge(
        straight.at(1), rising, tx * np.sin(ANGLE) - up * np.cos(ANGLE), R * ANGLE, R
    )
    free = level.at(1)[0] - (face + GRIP)
    if free <= 0:
        raise ValueError("panel too close to the base for the level approach")
    exit_line = PathEdge(level.at(1), tx, up, free)
    inside = PathEdge(exit_line.at(1), tx, up, GRIP + PANEL)
    return (first, straight, level, exit_line, inside)


def cover(y, divisions=24):
    """Finite chord endpoints with enclosing jacket radius including circular sag."""
    a = []
    b = []
    r = []
    for edge in route(y):
        n = divisions if edge.radius else 1
        pts = edge.at(np.linspace(0, 1, n + 1))
        sag = (
            2 * edge.radius * np.sin(edge.length / (4 * n * edge.radius)) ** 2
            if edge.radius
            else 0.0
        )
        a.extend(pts[:-1])
        b.extend(pts[1:])
        r.extend([JACKET_MM / 2 + sag] * n)
    return np.asarray(a), np.asarray(b), np.asarray(r)


def run():
    DEST.mkdir(exist_ok=True)
    parts = route(0)
    used = sum(e.length for e in parts)
    assert 0 < used < CABINET_ALLOWANCE
    with (ROOT / "power-branch-bom.csv").open() as f:
        budget = list(csv.DictReader(f))
    rows = []
    for i, y in enumerate(LANES, 1):
        remaining = (
            float(budget[i - 1]["remaining_cabinet_and_local_allocation_mm"]) - used
        )
        rows.append(
            [
                f"J{i}",
                y,
                used - GRIP - PANEL,
                GRIP,
                PANEL,
                CABINET_ALLOWANCE - used,
                remaining - (CABINET_ALLOWANCE - used),
                float(budget[i - 1]["one_way_allocation_mm"]),
            ]
        )
    with (DEST / "branch-allocations.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "branch",
                "root_y_mm",
                "exposed_to_cabinet_grip_mm",
                "cabinet_grip_mm",
                "panel_mm",
                "remaining_internal_cabinet_mm",
                "remaining_local_arm_mm",
                "one_way_model_mm",
            ]
        )
        w.writerows(rows)
    (DEST / "route.json").write_text(
        json.dumps(
            dict(
                panel_front_x_mm=FACE,
                height_mm=ENTRY_Z,
                channels_y_mm=LANES,
                centerline_to_inner_panel_mm=used,
                inside_allowance_remaining_mm=CABINET_ALLOWANCE - used,
                jacket_mm=JACKET_MM,
                segments=[
                    dict(
                        start=e.start.tolist(),
                        end=e.at(1).tolist(),
                        length_mm=e.length,
                        radius_mm=e.radius or None,
                    )
                    for e in parts
                ],
                minimum_table_jacket_gap_mm=57 - R - JACKET_MM / 2,
                pair_gap_mm=10 - JACKET_MM,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
