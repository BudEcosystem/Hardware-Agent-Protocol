"""Independent fixed-length J2-to-J3 leads on channels three and four."""

from dataclasses import dataclass, asdict
import json

import numpy as np

from joint_mount_chd_cable_spans import BASE, CLAMP, DEFAULT_RADIUS, OUT, JACKET_MM
from joint_mount_chd_distal_cable import middle
from joint_mount_chd_swept_cable import rz
from kit import Layout, transform

DEST = OUT / "middle"
LENGTH = 610.7610416728244


@dataclass(frozen=True)
class Span:
    lane: int
    source_clock: int
    departure: float
    arrival: float
    source_yaw: float
    target_yaw: float
    length: float = LENGTH


LEADS = (Span(3, 3, 45, 45, 0, -40), Span(4, 3, 45, 65, 0, -40))


def relative_frame():
    f = Layout.read(BASE / "layout.json").frames([0.0] * 4)[0]
    return np.linalg.inv(f[4]) @ f[8]


def local_bend(lane, z, sign, yaw, theta):
    """Points on a clamp exit circle with yaw measured about local Z from +Y."""
    side = transform(roll_z=yaw)[:3, 1]
    axis = np.array([0.0, 0.0, sign])
    t = np.asarray(theta)[..., None]
    return np.array([10 * lane - 25, 64.0, z]) + DEFAULT_RADIUS * (
        side * (1 - np.cos(t)) + axis * np.sin(t)
    )


def geometry(q, lead):
    q = np.atleast_1d(q)
    ang, turn = np.deg2rad([lead.departure, lead.arrival])
    S = transform(roll_z=90 * lead.source_clock)[:3, :3]
    F = rz(q) @ relative_frame()
    A = S @ local_bend(lead.lane, 75, 1, lead.source_yaw, ang)
    B = (F @ np.r_[local_bend(lead.lane, 57, -1, lead.target_yaw, turn), 1])[:, :3]
    u = S @ (
        transform(roll_z=lead.source_yaw)[:3, 1] * np.sin(ang) + [0, 0, np.cos(ang)]
    )
    v = F[:, :3, :3] @ (
        -transform(roll_z=lead.target_yaw)[:3, 1] * np.sin(turn) + [0, 0, np.cos(turn)]
    )
    chord = B - A
    end_length = DEFAULT_RADIUS * (ang + turn)

    def evaluate(k):
        _, a, b, handle = middle(chord, u, v, k)
        return end_length + a[0] * a[1] + b[0] * b[1] - lead.length, handle

    lo = np.zeros(len(q))
    hi = np.zeros(len(q))
    previous = 0.0
    old, old_handle = evaluate(previous)
    for k in np.geomspace(1e-6, 0.1, 180):
        value, handle = evaluate(k)
        found = (hi == 0) & (old_handle > 0) & (handle > 0) & (old * value <= 0)
        lo = np.where(found, previous, lo)
        hi = np.where(found, k, hi)
        if np.all(hi > 0):
            break
        previous, old, old_handle = k, value, handle
    if np.any(hi == 0):
        raise ValueError("no positive-handle fixed-length route at requested J2 angle")
    sign = np.sign(evaluate(lo)[0])
    for _ in range(43):
        k = (lo + hi) / 2
        keep = sign * evaluate(k)[0] > 0
        lo, hi = np.where(keep, k, lo), np.where(keep, hi, k)
    k = (lo + hi) / 2
    _, a, b, h = middle(chord, u, v, k)
    if np.any(h <= 0):
        raise ValueError("invalid biarc join")
    lengths = np.stack(
        np.broadcast_arrays(
            DEFAULT_RADIUS * ang, a[0] * a[1], b[0] * b[1], DEFAULT_RADIUS * turn
        ),
        axis=1,
    )
    return dict(A=A, B=B, u=u, v=v, S=S, F=F, a=a, b=b, lengths=lengths, k=k)


def sections(lead, g, fraction):
    a, b = np.deg2rad([lead.departure, lead.arrival])
    front = local_bend(lead.lane, 75, 1, lead.source_yaw, fraction * a) @ g["S"].T
    end = local_bend(lead.lane, 57, -1, lead.target_yaw, (1 - fraction) * b)
    rear = end @ g["F"][:, :3, :3].transpose(0, 2, 1) + g["F"][:, None, :3, 3]

    def arc(start, tan, definition, f):
        r, ang, inward = definition
        t = ang[:, None, None] * f[None, :, None]
        return start + r[:, None, None] * (
            np.sin(t) * tan + (1 - np.cos(t)) * inward[:, None, :]
        )

    one = arc(g["A"], g["u"], g["a"], fraction)
    two = arc(g["B"][:, None, :], -g["v"][:, None, :], g["b"], 1 - fraction)
    return np.stack([np.broadcast_to(front, one.shape), one, two, rear], axis=1)


def run():
    DEST.mkdir(exist_ok=True)
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    uq = np.unique(q[:, 1])
    rows = []
    for lead in LEADS:
        g = geometry(uq, lead)
        tangent = (
            g["u"] * np.cos(g["a"][1])[:, None] + g["a"][2] * np.sin(g["a"][1])[:, None]
        )
        end = (
            g["v"] * np.cos(g["b"][1])[:, None] - g["b"][2] * np.sin(g["b"][1])[:, None]
        )
        minrad = float(min(g["a"][0].min(), g["b"][0].min()))
        length_error = float(np.max(abs(g["lengths"].sum(1) - lead.length)))
        error = float(np.linalg.norm(tangent - end, axis=1).max())
        assert minrad >= DEFAULT_RADIUS and length_error < 1e-8 and error < 1e-9
        rows.append(
            dict(
                parameters=asdict(lead),
                middle_radius_min_mm=minrad,
                length_error_mm=length_error,
                unit_tangent_error=error,
            )
        )
    (DEST / "routes.json").write_text(
        json.dumps(
            dict(
                states=len(q),
                unique_J2_angles=len(uq),
                range_deg=np.rad2deg(uq[[0, -1]]).tolist(),
                assumed_bend_radius_mm=DEFAULT_RADIUS,
                jacket_mm=JACKET_MM,
                leads=rows,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
