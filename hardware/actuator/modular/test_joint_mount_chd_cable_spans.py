import itertools
import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from joint_mount_chd_cable_spans import (
    BASE,
    CLAMP,
    DEFAULT_RADIUS,
    OUT,
    endpoints,
    projection_bound,
    screen,
)
from joint_mount_chd_distal_cable import CUT_MM, distal_frame, points
from kit import Layout, transform


def test_length_bound_handles_straight_quarter_circle_and_overlapping_turns():
    x, y, _ = np.eye(3)
    radius = 12
    assert projection_bound(25 * x, x, x, radius) == pytest.approx(25)
    assert projection_bound(radius * (x + y), x, y, radius) == pytest.approx(
        radius * np.pi / 2
    )
    # Short positive chord where initial/end tangent cones overlap.
    chord = 0.2 * x
    angle = 1.2
    t = np.array([np.cos(angle), np.sin(angle), 0])
    length = projection_bound(chord, t, t, radius)
    arc = np.linspace(0, length, 4001)
    theta = np.maximum.reduce(
        [angle - arc / radius, angle - (length - arc) / radius, np.zeros_like(arc)]
    )
    assert np.trapezoid(np.cos(theta), arc) == pytest.approx(0.2, abs=1e-8)


def test_bound_never_exceeds_length_of_constructed_spatial_curves():
    rng = np.random.default_rng(5721)
    for _ in range(120):
        start = rng.normal(size=3)
        start /= np.linalg.norm(start)
        t = start.copy()
        chord = np.zeros(3)
        length = 0
        for _ in range(5):
            normal = np.cross(t, rng.normal(size=3))
            normal /= np.linalg.norm(normal)
            r = rng.uniform(10, 40)
            angle = rng.uniform(0.02, 1.8)
            chord += r * (np.sin(angle) * t + (1 - np.cos(angle)) * np.cross(normal, t))
            length += angle * r
            t = Rotation.from_rotvec(normal * angle).apply(t)
        assert projection_bound(chord, start, t, 10) <= length + 1e-10


def test_pair_transform_matches_full_clocked_arm_at_recorded_load_angles():
    layout = Layout.read(BASE / "layout.json")
    nominal = np.array(layout.frames([0] * 4)[0])[[0, 4, 8, 10]]
    rel = np.linalg.inv(nominal[:-1]) @ nominal[1:]
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"][::36793]
    for angles, (i, j) in itertools.product(q, [(0, 0), (1, 2), (3, 1)]):
        worlds = np.array(layout.frames(np.rad2deg(angles))[0])[[0, 4, 8, 10]]
        r = DEFAULT_RADIUS
        for span in range(3):
            chord, start, end = endpoints(rel[span], angles[span], 4, (i, j), r)
            source = worlds[span] @ transform(roll_z=90 * i)
            target = worlds[span + 1] @ transform(roll_z=90 * j)
            delta = (
                target @ [15, 64 + r, 57 - r, 1] - source @ [15, 64 + r, 75 + r, 1]
            )[:3]
            rot = worlds[span, :3, :3]
            np.testing.assert_allclose(rot @ chord, delta, atol=1e-8)
            np.testing.assert_allclose(rot @ start, source[:3, 1], atol=1e-8)
            np.testing.assert_allclose(rot @ end, -target[:3, 1], atol=1e-8)


def test_independent_circular_edges_close_at_fixed_length():
    frame = distal_frame()
    for deg in np.linspace(0, 24.95, 20):
        arcs = points(frame, np.deg2rad(deg))
        np.testing.assert_allclose(arcs[:-1, -1], arcs[1:, 0], atol=1e-8)
        whole = 0
        for left, mid, right in arcs:
            u = mid - left
            v = right - mid
            r = (
                np.linalg.norm(u)
                * np.linalg.norm(v)
                * np.linalg.norm(right - left)
                / (2 * np.linalg.norm(np.cross(u, v)))
            )
            whole += 4 * r * np.arcsin(np.clip(np.linalg.norm(u) / (2 * r), 0, 1))
            assert r >= DEFAULT_RADIUS - 1e-8
        assert whole == pytest.approx(CUT_MM, abs=1e-7)
        assert screen(frame, np.deg2rad(deg), 4, (0, 2), DEFAULT_RADIUS) > whole


def test_installed_dress_cannot_use_original_span_allocations():
    report = json.loads((OUT / "study.json").read_bytes())
    assert report["samples"] == 261595
    assert report["arrangements_not_excluded_by_length"] == 0
    assert report["installed"]["largest_span_shortfall_mm"] > 280
    assert report["minimax_length_candidate"]["largest_span_shortfall_mm"] > 60
