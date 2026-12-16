"""Independent lever-arm, signed load and home-calibration tests for the CHD study."""

import numpy as np
import pytest

from joint_mount_chd_bearing_loads import at_center, metrics
from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_layout import CandidateLayout, OUT


def test_bearing_plane_shift_and_coupled_loads():
    force = np.array([3.0, -4.0, -9.0])
    point = np.array([0.04, 0.08, 0.14])
    couple = np.array([1.0, 2.0, 3.0])
    w = np.r_[force, couple + np.cross(point, force)]
    shifted = at_center(w, 88.05)
    np.testing.assert_allclose(
        shifted[3:], couple + np.cross(point - [0, 0, 0.08805], force)
    )
    np.testing.assert_allclose(at_center(shifted, -88.05), w)
    np.testing.assert_allclose(
        metrics(shifted), [5.0, 0.0, 9.0, np.linalg.norm(shifted[3:5]), abs(shifted[5])]
    )


def test_home_transform_applies_at_all_tool_offsets():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    with pytest.raises(ValueError):
        BearingRegistration(layout, (), 0)
    q = np.deg2rad([[0, 0, 0, 0], [-40, 15, 17, -7]])
    tip = np.array([layout.frames(np.degrees(a))[1] for a in q])
    point = tip[:, :3, 3] + 50 * tip[:, :3, 2]
    a = BearingRegistration(layout, (), 100000)
    b = BearingRegistration(layout, (), 30000)
    twist = a.residual(q, point)
    np.testing.assert_allclose(twist[0], 0, atol=1e-12)
    assert np.linalg.norm(twist[1, :3]) > 0.01
    np.testing.assert_allclose(b.residual(q, point), twist * 10 / 3, atol=1e-12)
    translation = a.residual(q, tip[:, :3, 3])[:, :3] + np.cross(
        twist[:, 3:], 50 * tip[:, :3, 2]
    )
    np.testing.assert_allclose(translation, twist[:, :3], atol=1e-12)


def test_contact_compliance_uses_same_bearing_stiffness_as_gravity():
    from joint_mount_chd_trial import candidate_chain

    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    q = np.deg2rad([[42, 19, -12, 5]])
    bodies = {
        k: np.zeros((6, 6))
        for k in ("link", "elbow", "stator-carrier", "rotor-adapter")
    }
    pose, soft, gear = candidate_chain(layout, q, bodies, bearing_stiffness=60000)
    _, nominal, previous = candidate_chain(layout, q, bodies)
    frames, tip = layout.frames(np.degrees(q[0]))
    np.testing.assert_allclose(pose[0], tip, atol=1e-10)
    np.testing.assert_allclose(gear, previous)
    expected = np.zeros((6, 6))
    for (kind, _), frame in zip(layout.modules, frames, strict=True):
        if kind == "joint":
            lever = tip[:3, 3] - frame[:3, 3] - 88.05 * frame[:3, 2]
            for axis in frame[:3, :2].T:
                column = np.r_[np.cross(axis, lever), axis]
                expected += np.outer(column, column) * (1 / 60000 - 1 / 100000) / 1000
    np.testing.assert_allclose((soft - nominal)[0], expected, atol=1e-13)
