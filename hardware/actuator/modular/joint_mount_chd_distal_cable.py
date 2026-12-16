"""Fixed-length four-arc distal power lead across the repeated stator clamps."""

from dataclasses import dataclass
import json
import numpy as np

from joint_mount_chd_cable_spans import BASE, CLAMP, DEFAULT_RADIUS, OUT
from kit import Layout, transform


@dataclass(frozen=True)
class Dress:
    cut_mm: float
    source_angle: float
    target_angle: float
    clock: int


# Free allocation closes to the distributed electrical branch length, subtracting the grip.
SELECTED = Dress(361.3805208364121, 38, 76, 2)
REJECTED = Dress(535.0, 90, 90, 3)
CUT_MM = SELECTED.cut_mm


def local_tip(angle, z, sign):
    return np.array(
        [
            15,
            64 + DEFAULT_RADIUS * (1 - np.cos(angle)),
            z + sign * DEFAULT_RADIUS * np.sin(angle),
        ]
    )


def anchors(frame, radians, dress):
    a, b = np.deg2rad([dress.source_angle, dress.target_angle])
    target = frame @ transform(roll_z=90 * dress.clock)

    def rotate(v):
        x, y, z = v[:3]
        return np.stack(
            [
                np.cos(radians) * x - np.sin(radians) * y,
                np.sin(radians) * x + np.cos(radians) * y,
                np.full_like(radians, z),
            ],
            axis=-1,
        )

    chord = rotate(target @ np.r_[local_tip(b, 57, -1), 1]) - local_tip(a, 75, 1)
    return (
        chord,
        np.array([0, np.sin(a), np.cos(a)]),
        rotate(target[:3, :3] @ [0, -np.sin(b), np.cos(b)]),
    )


def arc(chord, tangent):
    """Radius, angle and inward normal of the circle through a second point."""
    axial = np.sum(chord * tangent, axis=-1)
    transverse = chord - axial[..., None] * tangent
    side = np.linalg.norm(transverse, axis=-1)
    if np.any(side < 1e-8):
        raise ValueError("degenerate circular arc")
    radius = np.sum(chord * chord, axis=-1) / (2 * side)
    return radius, 2 * np.arctan2(side, axial), transverse / side[..., None]


def middle(chord, start, end, inverse_handle):
    # Rational biarc tangent construction with d1 = 1/inverse_handle. At zero
    # evaluate the finite limit directly, avoiding singular control points.
    den = 2 * (
        inverse_handle * np.sum(chord * end, axis=-1) + 1 - np.sum(start * end, axis=-1)
    )
    d2 = (
        np.sum(chord * chord, axis=-1) * inverse_handle
        - 2 * np.sum(chord * start, axis=-1)
    ) / den
    mid = (chord + d2[..., None] * (start - end)) / (1 + inverse_handle * d2)[..., None]
    a = arc(mid, start)
    b = arc(mid - chord, -end)
    return mid, a, b, d2


def geometry(frame, radians, dress=SELECTED):
    chord, u, v = anchors(frame, radians, dress)
    exit_length = DEFAULT_RADIUS * np.deg2rad(dress.source_angle + dress.target_angle)

    def evaluation(k):
        _, a, b, handle = middle(chord, u, v, k)
        return a[0] * a[1] + b[0] * b[1] + exit_length - dress.cut_mm, handle > 0

    # The rational construction also has roots with negative tangent handles.
    # Bracket a connected positive-handle branch before refining its free length.
    lower = np.zeros_like(radians)
    upper = np.zeros_like(radians)
    previous = 0.0
    old, valid_old = evaluation(previous)
    for k in np.geomspace(1e-6, 0.1, 180):
        value, valid = evaluation(k)
        found = (upper == 0) & valid_old & valid & (old * value <= 0)
        lower = np.where(found, previous, lower)
        upper = np.where(found, k, upper)
        if np.all(upper > 0):
            break
        previous, old, valid_old = k, value, valid
    if np.any(upper == 0):
        raise ValueError("pose has no bracket on the selected positive-handle branch")
    sign = np.sign(evaluation(lower)[0])
    for _ in range(43):
        k = (lower + upper) / 2
        same_side = sign * evaluation(k)[0] > 0
        lower, upper = np.where(same_side, k, lower), np.where(same_side, upper, k)
    mid, a, b, d2 = middle(chord, u, v, (upper + lower) / 2)
    if np.any(d2 <= 0):
        raise ValueError("invalid tangent handles")
    tangent_a = u * np.cos(a[1])[..., None] + a[2] * np.sin(a[1])[..., None]
    tangent_b = v * np.cos(b[1])[..., None] - b[2] * np.sin(b[1])[..., None]
    return dict(
        chord=chord,
        mid=mid,
        start=u,
        end=v,
        a=a,
        b=b,
        length_error=np.abs(a[0] * a[1] + b[0] * b[1] + exit_length - dress.cut_mm),
        tangent_error=np.linalg.norm(tangent_a - tangent_b, axis=-1),
    )


def points(frame, radians, dress=SELECTED):
    """Return start, halfway and finish triplets for each exact circular edge in J3 coordinates."""
    geom = geometry(frame, np.asarray(radians), dress)
    a, b = np.deg2rad([dress.source_angle, dress.target_angle])
    A = local_tip(a, 75, 1)
    B = A + geom["chord"]
    destination = (
        transform(roll_z=np.rad2deg(radians))
        @ frame
        @ transform(roll_z=90 * dress.clock)
    )
    front = np.array([local_tip(t, 75, 1) for t in np.linspace(0, a, 3)])
    rear = np.array(
        [
            (destination @ np.r_[local_tip(t, 57, -1), 1])[:3]
            for t in np.linspace(b, 0, 3)
        ]
    )

    def samples(point, tangent, definition):
        r, theta, normal = definition
        t = np.linspace(0, theta, 3)[:, None]
        return point + r * (tangent * np.sin(t) + normal * (1 - np.cos(t)))

    arcs = np.array(
        [
            front,
            samples(A, geom["start"], geom["a"]),
            samples(B, -geom["end"], geom["b"])[::-1],
            rear,
        ]
    )
    np.testing.assert_allclose(arcs[:-1, -1], arcs[1:, 0], atol=1e-8)
    return arcs


def distal_frame():
    layout = Layout.read(BASE / "layout.json")
    frames = layout.frames([0] * 4)[0]
    return np.linalg.inv(frames[8]) @ frames[10]


def run():
    frame = distal_frame()
    q = np.unique(np.load(CLAMP / "bench-motion/traces.npz")["q"][:, 2])
    geom = geometry(frame, q)
    worst_length = float(geom["length_error"].max())
    worst_tangent = float(geom["tangent_error"].max())
    min_middle = float(np.minimum(geom["a"][0], geom["b"][0]).min())
    assert min_middle >= DEFAULT_RADIUS and worst_length < 1e-8 and worst_tangent < 1e-9
    (OUT / "distal-shape.json").write_text(
        json.dumps(
            dict(
                clocks=[0, SELECTED.clock],
                end_bend_degrees=[SELECTED.source_angle, SELECTED.target_angle],
                lane=4,
                free_cut_mm=CUT_MM,
                radius_mm=DEFAULT_RADIUS,
                unique_source_angles=len(q),
                angle_range_deg=np.rad2deg(q[[0, -1]]).tolist(),
                minimum_middle_arc_radius_mm=min_middle,
                max_length_error_mm=worst_length,
                max_biarc_unit_tangent_discontinuity=worst_tangent,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
