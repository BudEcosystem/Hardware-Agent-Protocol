"""Check measurement identifiability and directional bearing transfer independently."""

import numpy as np
import pytest
from joint_mount_chd_bearing_alignment import finite_error
from joint_mount_chd_bearing_gravity import BearingRegistration, transverse_compliance
from joint_mount_chd_layout import CandidateLayout, OUT
from joint_mount_chd_tilt_bench import qualified_reduce
from joint_mount_chd_tilt_challenge import synthetic
from joint_mount_chd_tilt_heads import checks
from joint_mount_chd_trial import candidate_chain


def test_joint_fit_bounds_contain_imposed_weak_axis_and_detect_warm_remount():
    rows, cfg = synthetic("warm-remount")
    r = qualified_reduce(rows, cfg, checks())
    assert r["status"] == "below target" and r["reference_checks"] == 80
    for block, v in r["blocks"].items():
        lo, hi = v["weak_axis_stiffness_bounds_nm_rad"]
        assert lo <= (105000 if block == "B-warm" else 150000) <= hi
        assert v["holdout_compatible"] and v["holdout_total_error_bound_urad"] <= 20


def test_independent_differential_and_common_checks_detect_bad_heads():
    rows, cfg = synthetic("stiff")
    readings = checks("differential attenuation")
    r = qualified_reduce(rows, cfg, readings)
    assert r["status"] == "unresolved" and "rotor-only" in r["reason"]
    with pytest.raises(ValueError, match="duplicate"):
        qualified_reduce(rows, cfg, [*readings[:-1], readings[0]])
    readings = checks()
    readings[4]["serial"] = "different"
    with pytest.raises(ValueError, match="identity"):
        qualified_reduce(rows, cfg, readings)


def test_matrix_model_matches_scalar_and_independent_rotated_springs():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    q = np.deg2rad([[0, 0, 0, 0], [42, 19, -12, 5], [-30, 22, 11, 27]])
    parts = {
        key: np.zeros((6, 6))
        for key in ("link", "elbow", "stator-carrier", "rotor-adapter")
    }
    K = np.tile(125000.0 * np.eye(2), (4, 1, 1))
    tip, c, _ = candidate_chain(layout, q, parts, bearing_stiffness=125000)
    mat_tip, mat_c, _ = candidate_chain(layout, q, parts, bearing_stiffness=K)
    np.testing.assert_allclose(mat_c, c, rtol=1e-12, atol=1e-14)
    np.testing.assert_array_equal(tip, mat_tip)
    for scalar in [125000, K]:
        reg = BearingRegistration(layout, (), scalar)
        residual = reg.residual(q, tip[:, :3, 3])
        if np.ndim(scalar) == 0:
            scalar_result = residual
        else:
            np.testing.assert_allclose(residual, scalar_result, atol=1e-12)
    K[1] = [[165000.0, -35000.0], [-35000.0, 130000.0]]
    _, changed, _ = candidate_chain(layout, q, parts, bearing_stiffness=K)
    reg = BearingRegistration(layout, (), K)
    for i, pose in enumerate(q):
        frames, t = layout.frames(np.rad2deg(pose))
        f = [
            frame
            for (kind, _), frame in zip(layout.modules, frames, strict=True)
            if kind == "joint"
        ][1]
        rates, vec = np.linalg.eigh(K[1])
        lever = t[:3, 3] - f[:3, 3] - reg.height_m * 1000 * f[:3, 2]
        predicted = np.zeros((6, 6))
        for spring, k in zip((f[:3, :2] @ vec).T, rates, strict=True):
            column = np.r_[np.cross(spring, lever), spring]
            predicted += np.outer(column, column) * (1 / k - 1 / 125000) / 1000
        np.testing.assert_allclose(changed[i] - c[i], predicted, atol=1e-13)
        correction = finite_error(reg, pose)
        tool = np.r_[tip[i, :3, 3], 1]
        shift = (correction @ tool - tool)[:3]
        np.testing.assert_allclose(
            reg.absolute(q[i : i + 1], tool[None, :3])[0, :3], shift, atol=0.001
        )


def test_directional_properties_reject_nonphysical_matrices():
    for bad in (
        np.ones((2, 2)),
        np.tile([[1, 2], [0, 1]], (4, 1, 1)),
        np.tile([[1, 2], [2, 1]], (4, 1, 1)),
        np.tile([[np.nan, 0], [0, 1]], (4, 1, 1)),
    ):
        with pytest.raises(ValueError):
            transverse_compliance(bad, 4)


def test_postcheck_cannot_be_measured_before_the_load_cycle_finishes():
    rows, cfg = synthetic("stiff")
    readings = checks()
    after = next(
        r for r in readings if r["epoch"] == "after" and r["position"] == "zero"
    )
    after["acquired_s"] = 99.0
    with pytest.raises(ValueError, match="bracket"):
        qualified_reduce(rows, cfg, readings)
