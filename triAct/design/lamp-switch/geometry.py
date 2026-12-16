"""Pusher/rocker geometry in millimetres. Local x across cap, y across its width, z outward."""

import json
import math
from pathlib import Path
import numpy as np

P = Path(__file__).resolve().parent
RAW = json.loads((P / "cad/factory-section.json").read_text())
SECTION = np.array(RAW["section_xz"])
PIVOT = np.array(RAW["pivot_xz"])
TILT = RAW["rocker_half_angle_deg"]
ORIGIN = np.array([40.0, -119.0, 26.0])
DRIVE_R = 12.0
PRESS_ANGLE = 47.0
PARK_TIP = 10.0
PAD_X = 5.9
TIP_R = 1.15
PRELOAD_N = 0.9
SPRING_N_MM = 0.50
SPRING_TRAVEL = 8.6
SENSOR_X = 6.2
SENSOR_HEIGHT = 10.10
HORN_H = 42.0


def rocker(q):
    # The supplied CAD pose is OFF (-1). Symmetry about its real pivot supplies opposite pose.
    a = math.radians((q + 1) * TILT)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return (SECTION - PIVOT) @ rot.T + PIVOT


def surface(q, x):
    pts = rocker(q)
    # Real rocker side walls can double back below the skin. Take the upper intersection.
    xx, zz = pts.T
    mask = (np.minimum(xx[:-1], xx[1:]) <= x) & (np.maximum(xx[:-1], xx[1:]) >= x)
    keep = np.flatnonzero(mask)
    if not len(keep):
        raise ValueError(("outside cap", q, x))
    return max(
        zz[i] + (x - xx[i]) / (xx[i + 1] - xx[i]) * (zz[i + 1] - zz[i])
        for i in keep
        if abs(xx[i + 1] - xx[i]) > 1e-10
    )


def pad_surface(q, side):
    # Rounded pad: planar rocker section + circular offset. x is constant along the guide.
    offs = np.linspace(-TIP_R, TIP_R, 41)
    return max(
        surface(q, side * PAD_X + u) + math.sqrt(max(0, TIP_R**2 - u**2)) - TIP_R
        for u in offs
    )


def displacement(angle, side):
    return side * DRIVE_R * math.sin(math.radians(angle))


def compression(angle, q, side):
    return max(0, pad_surface(q, side) - PARK_TIP - displacement(angle, side))


def world(v):
    v = np.asarray(v)
    return ORIGIN + np.stack((v[..., 0], -v[..., 2], v[..., 1]), axis=-1)


def argument(world_point):
    x, y, z = np.asarray(world_point) - ORIGIN
    return x, z, -y


def snap_progress(angle, direction):
    """Bench assumption: 1.20–1.80 N resistance up to unstable centre, then bistable snap."""
    side = -direction

    def force_at(u):
        q = direction * (-1 + 2 * u)
        c = compression(angle, q, side)
        return (PRELOAD_N + SPRING_N_MM * c if c > 0 else 0) - (1.2 + 1.2 * u)

    if force_at(0) < 0:
        return -direction
    if force_at(0.5) >= 0:
        return float(direction)
    lo, hi = 0.0, 0.5
    for _ in range(16):
        mid = (lo + hi) / 2
        if force_at(mid) >= 0:
            lo = mid
        else:
            hi = mid
    return direction * (-1 + lo + hi)


def transform(group, angle, q):
    M = np.eye(4)
    if group in ("horn", "rocker"):
        origin = (
            np.array([0, 0, HORN_H])
            if group == "horn"
            else np.array([PIVOT[0], 0, PIVOT[1]])
        )
        a = math.radians(angle if group == "horn" else (q + 1) * TILT)
        M[:3, :3] = [
            [math.cos(a), 0, -math.sin(a)],
            [0, 1, 0],
            [math.sin(a), 0, math.cos(a)],
        ]
        M[:3, 3] = origin - M[:3, :3] @ origin
    elif group != "fixed":
        key, part = group.split()
        side = -1 if key == "I" else 1
        dz = displacement(angle, side)
        c = compression(angle, q, side)
        if part == "tip":
            dz += c
        if part == "spring":
            M[2, 2] = 1 - c / 16.2
            dz += 31.0 * (1 - M[2, 2])
        M[2, 3] = dz
    return M


MOUNT = np.array(
    [[1, 0, 0, ORIGIN[0]], [0, 0, -1, ORIGIN[1]], [0, 1, 0, ORIGIN[2]], [0, 0, 0, 1.0]]
)


def cycle(frame):
    t = (frame - 350) % 90
    direction = 1 if t < 45 else -1
    t %= 45
    if t < 20:
        angle = direction * PRESS_ANGLE * t / 19
        return angle, snap_progress(angle, direction)
    if t < 36:
        return direction * PRESS_ANGLE * (35 - t) / 15, float(direction)
    return 0.0, float(direction)
