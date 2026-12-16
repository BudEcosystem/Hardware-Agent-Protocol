"""Revised cabinet geometry with a retained first bend and a broader recovery bend."""

import numpy as np
from joint_mount_chd_cabinet import (
    DEST as BASE_DEST,
    PathEdge,
    LANES,
    FACE,
    GRIP,
    PANEL,
    ENTRY_Z,
    ANGLE,
)

DEST = BASE_DEST / "guided"
FIRST = 51.5
SECOND = 65.0
GROOVE = 3.40
INNER = FIRST - 12
OUTER = FIRST + 4.65
STATIONS = (65.0, 115.0)


def route(y):
    start = np.array([-64.0, y, 57.0])
    tx = np.array([-1.0, 0.0, 0.0])
    up = np.array([0.0, 0.0, 1.0])
    turn = PathEdge(start, -up, tx, FIRST * (np.pi / 2 + ANGLE), FIRST)
    rise = (ENTRY_Z - turn.at(1)[2] - SECOND * (1 - np.cos(ANGLE))) / np.sin(ANGLE)
    straight = PathEdge(turn.at(1), turn.end_tangent(), up, rise)
    level = PathEdge(
        straight.at(1),
        straight.tangent,
        tx * np.sin(ANGLE) - up * np.cos(ANGLE),
        SECOND * ANGLE,
        SECOND,
    )
    last = PathEdge(level.at(1), tx, up, level.at(1)[0] - FACE - GRIP)
    return turn, straight, level, last, PathEdge(last.at(1), tx, up, GRIP + PANEL)


def radial(radius, deg):
    t = np.deg2rad(deg)
    return np.array([-64 - FIRST + radius * np.cos(t), 57 - radius * np.sin(t)])


def landmarks():
    for lane, y in enumerate(LANES, 1):
        for i, edge in enumerate(route(y)):
            for j, pt in enumerate(edge.at([0.0, 0.5, 1.0])):
                yield f"cabinet-lead-{lane}-{i}-{j}", pt
