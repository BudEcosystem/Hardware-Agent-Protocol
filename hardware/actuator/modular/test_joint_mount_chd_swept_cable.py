import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from joint_mount_chd_cable_spans import BASE, CLAMP, JACKET_MM
from joint_mount_chd_camera_stand import top_limit
from joint_mount_chd_distal_cable import distal_frame, points
from joint_mount_chd_swept_cable import (
    DEST,
    SLICES,
    box_distance,
    chain,
    envelopes,
    fixture_bound,
    local_boxes,
)
from kit import Layout, transform


def test_balls_enclose_native_arc_through_three_points():
    q = np.deg2rad([0.0, 5.0, 18.0, 24.94])
    xyz, rad = envelopes(q)
    for i, a in enumerate(q):
        for j, (start, mid, end) in enumerate(points(distal_frame(), a)):
            u, v = mid - start, end - start
            n = np.cross(u, v)
            n /= np.linalg.norm(n)
            center = start + np.linalg.solve(
                np.array([u, v, n]), [u @ u / 2, v @ v / 2, 0]
            )
            arm = start - center
            fraction = np.linspace(0, 1, 501)
            total = 4 * np.arcsin(
                np.linalg.norm(mid - start) / (2 * np.linalg.norm(arm))
            )
            circle = center + Rotation.from_rotvec(
                (total * fraction)[:, None] * n
            ).apply(arm)
            index = np.minimum((fraction * SLICES).astype(int), SLICES - 1) + j * SLICES
            assert (
                np.max(
                    np.linalg.norm(circle - xyz[i, index], axis=1)
                    + JACKET_MM / 2
                    - rad[i, j]
                )
                < 1e-8
            )


def test_body_frame_and_block_bounds_contain_rigid_and_rotating_outputs():
    layout = Layout.read(BASE / "layout.json")
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"][::17003][:12]
    frames = chain(layout, q)
    pts, r = envelopes(q[:, 2])
    for group, target in frames.items():
        index, name = group.split("-")
        index = int(index)
        lo, hi, _ = local_boxes(pts, r, frames["8-fixed"], target, 4)
        for i, angles in enumerate(q):
            chain_frames, tcp = layout.frames(np.rad2deg(angles))
            expected = (chain_frames + [tcp])[index]
            if name == "output":
                axis = sum(kind == "joint" for kind, _ in layout.modules[:index])
                expected = expected @ transform(roll_z=np.rad2deg(angles[axis]))
            np.testing.assert_allclose(target[i], expected, atol=1e-8)
            actual = np.linalg.inv(expected) @ chain_frames[8]
            centers = pts[i] @ actual[:3, :3].T + actual[:3, 3]
            assert np.all(centers >= lo[i // 4] - 1e-7) and np.all(
                centers <= hi[i // 4] + 1e-7
            )


def test_stand_height_matches_jacket_clearance_at_diagonal_corner():
    lo = np.array([[[9.0, 10.0, 100.0]]])
    hi = lo.copy()
    r = np.array([[11.0]])
    h = top_limit(lo, hi, r, [0, 0], 2)[0, 0]
    assert h == pytest.approx(88.0)
    low = np.array([-6.0, -6.0, 0])
    high = np.array([6.0, 6.0, h])
    assert (box_distance(lo, hi, low, high) - r).item() == pytest.approx(2.0)
    assert np.isinf(top_limit(lo + 100, hi + 100, r, [0, 0], 0)).all()


def test_oriented_fixture_bound_is_conservative_for_all_block_corners():
    rng = np.random.default_rng(7621)
    lo = rng.uniform(-70, 0, (8, 5, 3))
    hi = lo + rng.uniform(0, 35, lo.shape)
    box = dict(
        center=[70, 65, 42],
        axes=Rotation.from_rotvec([0.5, 0.3, -0.2]).as_matrix(),
        half=[5, 12, 21],
    )
    r = np.full((8, 5), 3.15)
    bound = fixture_bound(lo, hi, r, box)
    for _ in range(100):
        x = lo + rng.random(lo.shape) * (hi - lo)
        y = (x - box["center"]) @ box["axes"]
        exact = box_distance(y, y, -np.array(box["half"]), np.array(box["half"])) - r
        assert np.all(exact >= bound - 1e-9)


def test_native_verification_covers_all_motion_and_fixed_grip_arcs():
    report = json.loads((DEST / "native-clearance.json").read_bytes())
    assert report["samples"] == sum(report["modes"].values()) == 261595
    assert report["body_excluding_own_grip_arcs_lower_mm"] > 3
    assert min(report["invariant_grip_mouth_mm"].values()) == pytest.approx(1.05)
    assert report["fixture_lower_mm"] > 135
