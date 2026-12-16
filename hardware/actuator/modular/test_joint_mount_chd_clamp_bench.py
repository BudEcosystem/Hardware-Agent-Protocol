import csv
from itertools import product

import numpy as np
import pytest

from joint_mount_chd_clamp_motion import floor_rotation, velocities
from joint_mount_chd_clamp_pad_trial import FEET, Projection, survey
from joint_mount_chd_clamp_pad_verify import (
    independent_demands,
    rotor_moment,
    support_normals,
)
from joint_mount_chd_clamp_floor import ROOT
from joint_mount_chd_floor_support import shifted
from joint_mount_chd_clamp_level import diagonal_adjustment
from joint_mount_chd_clamp_guide_zone import candidates


def test_rigid_rotation_handles_both_vertical_limits_and_oblique_gravity():
    for g in ([0.0, 0.0, -9.81], [0.0, 0.0, 9.81], [1.0, 2.0, -3.0]):
        np.testing.assert_allclose(
            floor_rotation(g).apply(g), [0, 0, -np.linalg.norm(g)], atol=1e-12
        )
    with pytest.raises(ValueError):
        floor_rotation([0, 0, 0])


def test_load_side_difference_includes_initial_tick_and_flank_takeup():
    q = np.zeros((4, 4))
    q[2:, 0] = [0.001, 0.002]
    v, a = velocities(q, np.zeros(4))
    np.testing.assert_allclose(v[:, 0], [0, 0, 0.5, 0.5])
    np.testing.assert_allclose(a[:, 0], [0, 0, 250, 0])


def test_pad_projection_matches_direct_force_levers():
    rng = np.random.default_rng(15521)
    n = 61
    body = rng.normal(0, 25, (n, 6))
    body[:, 2] -= 100
    flange, axis, v, a = [rng.normal(size=(n, k)) for k in (3, 3, 4, 4)]
    axis /= np.linalg.norm(axis, axis=1)[:, None]
    points = np.stack([flange + ROOT + d * axis for d in (0.025, 0.050)], axis=1)
    expected = independent_demands(
        support_normals(24, True), shifted(body, ROOT), points, rotor_moment(v, a)
    )
    np.testing.assert_allclose(
        Projection(np.ones(4)).demand(body, flange, axis, v, a),
        expected,
        atol=1e-10,
        rtol=0,
    )


def test_survey_uses_coordinate_order_and_rejects_duplicate_or_nonfinite(tmp_path):
    def write(points, reading):
        p = tmp_path / "pads.csv"
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["x_m", "y_m", "measured_bench_only_n", "absolute_error_n"])
            for xy, value in zip(points, reading, strict=True):
                w.writerow([*xy, value, 2.0])
        return p

    np.testing.assert_equal(
        survey(write(FEET[::-1], [14, 13, 12, 11])), [9, 10, 11, 12]
    )
    with pytest.raises(ValueError):
        survey(write(FEET[[0, 1, 2, 2]], [14, 13, 12, 11]))
    with pytest.raises(ValueError):
        survey(write(FEET, [14, np.nan, 12, 11]))


def test_preload_adjustment_is_minimal_at_given_scale_increment():
    lower = np.array([178.15, 112.15, 112.15, 178.15])
    demand = np.array([117.20, 121.37, 115.02, 59.95])
    d = diagonal_adjustment(lower, demand, 5, 1)
    np.testing.assert_equal(d, [-15, 15, 15, -15])
    assert min(lower + d - demand) > 5 and min(lower + d * 14 / 15 - demand) < 5
    with pytest.raises(ValueError, match="no diagonal"):
        diagonal_adjustment(lower, demand + 100, 5, 1)


def test_guide_zone_covers_corners_of_the_stem_and_journal():
    frames = np.array([np.eye(3)])
    centers = np.array([[0.0, 0.0, 0.3]])
    axis = np.array([[0.0, 0.0, 1.0]])
    for sign in product((-1, 1), repeat=3):
        surface = centers[0] + np.array(sign) * [0.015, 0.024, 0.017]
        for depth in (0.010, 0.035, 0.050):
            flange = surface - depth * axis - [0.006, 0, 0]
            assert candidates(flange, axis, centers, frames, np.array([0.003])).item()
    assert not candidates(
        np.array([[0.18, 0, 0.3]]), axis, centers, frames, np.array([0.003])
    ).item()


def test_live_zone_uses_same_motion_padding_at_both_ends_of_each_interval():
    from joint_mount_chd_clamp_zone_trial import ZoneProjection

    projection = ZoneProjection.__new__(ZoneProjection)
    projection.centers = np.array([[0.0, 0.0, 0.3]])
    projection.frames = np.array([np.eye(3)])
    # The rigid sphere misses the box by 5 mm. One interval can cover 4 mm
    # beyond the fixed 3 mm geometry allowance. Both endpoints must count.
    x = 0.015 + np.hypot(0.020, 0.006) + 0.005
    flange = np.tile([x, 0, 0.27], (4, 1))
    axis = np.tile([0.0, 0.0, 1.0], (4, 1))
    q = np.zeros((4, 4))
    q[2:, 0] = 0.002
    f, m = projection.limits(q, flange, axis)
    np.testing.assert_array_equal(f[:, 0], [10, 30, 30, 10])
    np.testing.assert_allclose(m[:, 0], [0.004, 0.504, 0.504, 0.004])


def test_triggered_velocity_decay_stops_without_reversing():
    from joint_mount_chd_clamp_pad_verify import stops
    from joint_mount_chd_engaged_stop import delayed_stop

    q = np.array([-0.8, 0.4, -0.2, 0])
    v = np.array([-0.27, 0, 0.2, 0.15])
    for delay in (0, 20, 80):
        state = stops(q, v, delay)
        for actual, reference in zip(
            state, delayed_stop(q, v, delay, 180), strict=True
        ):
            np.testing.assert_allclose(actual, reference, atol=1e-12)
        p, s, a = state
        np.testing.assert_allclose(s[-1], 0, atol=1e-15)
        assert np.all(s * v >= -1e-12) and np.max(abs(a)) <= np.pi
