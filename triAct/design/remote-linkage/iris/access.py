"""Test installed tool-clearance cylinders outside the socket mouth at neutral."""

from pathlib import Path
from types import SimpleNamespace
import json
import math
import sys

import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path[:0] = [
    str(P),
    str(P.parents[1] / "service-fit/workstation"),
    str(P.parents[1]),
]
import build
import check
from mount_check import surface


def cylinder(origin, axis, r, h):
    u = np.eye(3)[np.argmin(abs(axis))]
    v = np.cross(axis, u)
    u = np.cross(v, axis)
    # Circumscribe the radius of the swept (turning) tool with a 64-gon.
    angles = np.linspace(0, 2 * math.pi, 64, endpoint=False)
    ring = origin + (
        np.cos(angles)[:, None] * u + np.sin(angles)[:, None] * v
    ) * r / math.cos(math.pi / 64)
    xyz = np.vstack([ring, ring + h * axis, origin, origin + h * axis])
    faces = []
    for i in range(64):
        j = (i + 1) % 64
        faces.extend(
            [(i, j, i + 64), (j, j + 64, i + 64), (128, j, i), (129, i + 64, j + 64)]
        )
    return SimpleNamespace(
        name="gauge",
        xyz=xyz,
        faces=np.array(faces),
        low=xyz.min(0),
        high=xyz.max(0),
        tree=None,
    )


def main():
    build.pose(0)
    parts, _ = check.gather()
    # mm across flats, external shaft length. Start just outside the screw or socket lip.
    gauges = [
        ("M3 left frame tie", (-31.8, 93.04, 150), (0, 1, 0), 2.5, 9.6),
        ("M3 right frame tie", (31.8, 93.04, 150), (0, 1, 0), 2.5, 28),
        ("M2 lower jaw left", (5.74, -9.4, 129.2), (1, 0, 0), 1.5, 25),
        ("M2 lower jaw right", (5.74, -54.6, 129.2), (1, 0, 0), 1.5, 25),
        ("M1.6 tip pinch", (34.65, -42, 117), (1, 0, 0), 1.3, 20),
        ("M2 crank keeper", (-54, 75.05, 150), (0, -1, 0), 1.5, 25),
        ("Crank shoulder slot", (-44, 72.16, 150), (0, -1, 0), 2.7, 17),
        ("Tip shoulder slot", (29, -42, 87.46), (0, 0, -1), 2.5, 20),
        ("Front crosshead shoulder slot", (29, -30, 87.46), (0, 0, -1), 2.5, 20),
    ]
    result = []
    for name, pt, axis, af, length in gauges:
        r = af / 2 if "slot" in name else af / math.sqrt(3)
        g = cylinder(np.array(pt), np.array(axis), r, length)
        hits = [
            p.name
            for p in parts
            if np.all(p.low <= g.high)
            and np.all(p.high >= g.low)
            and check.solid_hit(p, g)
        ]
        result.append(
            dict(
                use=name,
                origin_mm=pt,
                outward_axis=axis,
                shaft_swept_radius_mm=r,
                gauged_length_mm=length,
                contacts=sorted(set(hits)),
            )
        )
    # An 8-mm short-leg key enters the left rear M3 socket and leaves room for the pod.
    # Bound each intervening angular position by inflating the shaft by half-interval travel.
    name = "M3 left short-leg handle and lift-out"
    hits = set()
    max_r = 25.0
    rhex = 2.5 / math.sqrt(3)
    for lift in np.linspace(0, 1.6, 9):
        for phi in np.linspace(-32, 32, 65):
            direction = np.array(
                [math.cos(math.radians(phi)), 0, math.sin(math.radians(phi))]
            )
            center = np.array([-31.8, 100.0 + lift, 150])
            key = cylinder(
                center, direction, rhex + max_r * math.radians(0.5) + 0.10, max_r
            )
            for p in parts:
                if (
                    np.all(p.low <= key.high)
                    and np.all(p.high >= key.low)
                    and check.solid_hit(p, key)
                ):
                    hits.add(p.name)
    result.append(
        dict(
            use=name,
            offset_shank_mm=8,
            handle_mm=max_r,
            handle_arc_deg=[-32, 32],
            engagement_mm=1.35,
            key_withdrawal_mm=1.6,
            contacts=sorted(hits),
            entry_pitch_deg=60,
        )
    )
    assert all(not g["contacts"] for g in result), result
    print(result, flush=True)
    # The receipt lists any obstructed path alongside the required assembly order.
    (P / "review/access.json").write_text(
        json.dumps(
            dict(
                gauges=result,
                scope="Neutral pose. Volumes start just outside each socket opening, circular swept shaft only, no handle, hand, or measured tightening torque.",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
